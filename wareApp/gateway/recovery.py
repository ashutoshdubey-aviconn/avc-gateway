"""
Data recovery ("sync") handling, ported from legacy ``mqtt_client2`` on ``main``.

* ``consumption``: publish daily, then hourly, consumption for one aisle group
  from the last synced hour until now. If an earlier MQTT recovery for the
  same aisle group got no confirmation, fall back to HTTP recovery.
* ``loadTime``: publish hourly load runtime for one power source.

Published topics and payload formats are unchanged from legacy.
"""

import logging
import re
import time
from datetime import datetime, timedelta
from typing import Optional

import paho.mqtt.client as mqtt
from django.conf import settings
from django.utils import timezone

from wareApp.constants.topics import (
    recovery_daily_consumption_topic,
    recovery_hourly_consumption_topic,
    recovery_load_runtime_topic,
)
from wareApp.models import (
    AisleGroup,
    DailySiteReading,
    HourlySiteReading,
    RecoveryAttempt,
    SupplyLoadTimeShare,
)
from wareApp.utils.helpers import get_default_site_id, get_home_gateway_hgw_id

logger = logging.getLogger(__name__)

try:
    from wareApp.http_recovery.config import ODROID_API_URL, SERVER_API_URL
    from wareApp.http_recovery.subscribers import RecoverDataGateway
except Exception:
    logger.exception("HTTP recovery unavailable; MQTT-only recovery will be used")
    RecoverDataGateway = None
    ODROID_API_URL = None
    SERVER_API_URL = None

# Delay between hourly recovery publishes (legacy value). Keeps the cloud
# server from being flooded when many hours are recovered at once.
HOURLY_PUBLISH_DELAY_SECONDS = getattr(settings, "RECOVERY_HOURLY_PUBLISH_DELAY_SECONDS", 2)

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:\s+\d{1,2}(?::\d{2}(?::\d{2}(?:\.\d+)?)?)?)?")
_LOAD_TIME_RE = re.compile(
    r"Power_source : (.*), Missed_consumption_time_in_secs : (.*), Last_synced_hour : ([^']*)'?\s*$"
)


def _parse_datetime(value: str) -> Optional[datetime]:
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    parts = value.split()
    if len(parts) == 2 and parts[1].isdigit():
        try:
            return datetime.strptime(parts[0], "%Y-%m-%d").replace(hour=int(parts[1]))
        except ValueError:
            return None
    return None


def _parse_consumption_request(message: str, current_time: datetime):
    """Return ``(aisle_group_id, start_dt, end_dt, missed_seconds)``.

    Legacy format: ``missed:<secs>,aisle_group:<id>,last_entry:<YYYY-MM-DD> <H>``.
    """
    data = message.split(",")
    try:
        missed_seconds = float(data[0].split(":")[1])
    except (IndexError, ValueError):
        missed_seconds = 0.0

    aisle_group_id = None
    for token in data:
        lowered = token.lower()
        if ("aisle" in lowered or "leg" in lowered) and ":" in token:
            aisle_group_id = token.split(":", 1)[1].strip()
            break
    if aisle_group_id is None and len(data) > 1:
        aisle_group_id = data[1].split(":")[-1].strip()

    dates = _DATE_RE.findall(message)
    start_dt = _parse_datetime(dates[0]) if dates else None
    end_dt = _parse_datetime(dates[1]) if len(dates) > 1 else None
    if start_dt is None:
        start_dt = current_time.replace(minute=0, second=0, microsecond=0)
    if end_dt is None:
        end_dt = current_time
    return aisle_group_id, start_dt, end_dt, missed_seconds


def _http_fallback(attempt: RecoveryAttempt, aisle_group_id: str, start_dt: datetime) -> None:
    if RecoverDataGateway is None or not ODROID_API_URL or not SERVER_API_URL:
        logger.warning("HTTP recovery fallback not configured; skipping")
        return
    try:
        gateway = RecoverDataGateway()
        payload = {
            "Aisle_grp": aisle_group_id,
            "Last_Synced_hour": start_dt.strftime("%Y-%m-%d %H"),
        }
        resp = gateway.recover_data_from_odroid(ODROID_API_URL, payload)
        forward = gateway.send_data_to_server(SERVER_API_URL, resp)
        attempt.status = "http_sent"
        try:
            attempt.last_response = forward.json()
        except Exception:
            attempt.last_response = None
    except Exception:
        logger.exception("HTTP recovery fallback failed for aisle group %s", aisle_group_id)
        attempt.status = "failed"
    attempt.attempts += 1
    attempt.save()


def _recover_consumption(client, message: str, site, current_time: datetime) -> None:
    aisle_group_id, start_dt, end_dt, missed_seconds = _parse_consumption_request(message, current_time)
    if aisle_group_id is None:
        logger.warning("No aisle_group_id provided in consumption sync message: %s", message)
        return
    try:
        aisle_group_id_int = int(aisle_group_id)
    except ValueError:
        logger.warning("Invalid aisle_group_id value: %s", aisle_group_id)
        return
    aisle_group_id_str = str(aisle_group_id_int)

    logger.info(
        "Recovery requested: aisle_group=%s start=%s end=%s missed_seconds=%s",
        aisle_group_id_str,
        start_dt,
        end_dt,
        missed_seconds,
    )

    latest_attempt = (
        RecoveryAttempt.objects.filter(aisle_group__aisle_grp_id=aisle_group_id_int).order_by("-requested_at").first()
    )
    if latest_attempt is not None and latest_attempt.status == "published":
        age = (timezone.now() - latest_attempt.requested_at).total_seconds()
        threshold = getattr(settings, "RECOVERY_HTTP_FALLBACK_THRESHOLD_SECONDS", 300)
        max_attempts = getattr(settings, "RECOVERY_MAX_PUBLISH_ATTEMPTS", 3)
        if age > threshold or latest_attempt.attempts >= max_attempts:
            _http_fallback(latest_attempt, aisle_group_id_str, start_dt)
            return

    aisle_group = AisleGroup.objects.filter(site=site, aisle_grp_id=aisle_group_id_int).first()
    if aisle_group is None:
        logger.warning("Aisle group %s not found for site %s", aisle_group_id_str, getattr(site, "id", None))
        return
    gw_total_cumulative = aisle_group.cumulative_consumption

    site_id = get_default_site_id()
    gw_hgw_id = get_home_gateway_hgw_id()
    if site_id is None or gw_hgw_id is None:
        logger.warning("Missing site or gateway id for recovery topic")
        return

    attempt = RecoveryAttempt.objects.create(
        aisle_group=aisle_group,
        status="published",
        attempts=1,
        start_dt=start_dt,
        end_dt=end_dt,
    )

    # Daily consumption: one query for the whole range.
    daily = dict(
        DailySiteReading.objects.filter(
            leg_id=aisle_group_id_str,
            reading_for__gte=start_dt.date(),
            reading_for__lte=end_dt.date(),
        ).values_list("reading_for", "unit_consumption")
    )
    # Field gateways send ONE daily message with every date comma-joined,
    # then ONE hourly message with every hour comma-joined. Keep that format.
    recovery_dates, daily_unit_consumptions = "", ""
    day = start_dt.date()
    while day <= end_dt.date():
        value = daily.get(day)
        recovery_dates += day.strftime("%Y-%m-%d") + ","
        daily_unit_consumptions += f"{value}," if value is not None else "ERROR404,"
        day += timedelta(days=1)
    msg_payload = (
        "Aisle_group_id : "
        + aisle_group_id_str
        + "; Recovery_Dates : "
        + recovery_dates
        + "; Unit_consumptions : "
        + daily_unit_consumptions
        + "; GW_Total_cumulative : "
        + str(gw_total_cumulative)
    )
    client.publish(recovery_daily_consumption_topic(site_id, gw_hgw_id), msg_payload, qos=1, retain=False)

    # Hourly consumption: one query for the whole range.
    hour = start_dt.replace(minute=0, second=0, microsecond=0)
    end_hour = end_dt.replace(minute=0, second=0, microsecond=0)
    hourly = {}
    for reading_from, unit in HourlySiteReading.objects.filter(
        leg_id=aisle_group_id_str,
        reading_from__gte=hour,
        reading_from__lte=end_dt,
    ).values_list("reading_from", "unit_consumption"):
        hourly.setdefault(reading_from.replace(minute=0, second=0, microsecond=0), unit)

    recovery_hours, hourly_unit_consumptions = "", ""
    while hour <= end_hour:
        value = hourly.get(hour)
        recovery_hours += hour.strftime("%Y-%m-%d %H:%M:%S.%f") + ","
        hourly_unit_consumptions += f"{value}," if value is not None else "ERROR404,"
        hour += timedelta(hours=1)
    msg_payload = (
        "Aisle_group_id : "
        + aisle_group_id_str
        + "; Recovery_Hours : "
        + recovery_hours
        + "; Unit_consumptions : "
        + hourly_unit_consumptions
        + "; GW_total_cumulative : "
        + str(gw_total_cumulative)
    )
    client.publish(recovery_hourly_consumption_topic(site_id, gw_hgw_id), msg_payload, qos=1, retain=False)
    if HOURLY_PUBLISH_DELAY_SECONDS:
        # Legacy paced consecutive aisle-group recoveries by 2 s.
        time.sleep(HOURLY_PUBLISH_DELAY_SECONDS)

    logger.info("Hourly consumption for aisle group %s synced (attempt %s).", aisle_group_id_str, attempt.pk)


def _recover_load_time(client, message: str, current_time: datetime) -> None:
    m = _LOAD_TIME_RE.search(message.strip())
    if m is None:
        logger.warning("Could not parse sync info: %s", message)
        return
    power_source_raw, missed_time, sync_hour = (g.strip() for g in m.groups())
    try:
        power_source = int(power_source_raw)
    except ValueError:
        logger.warning("Invalid power source in loadTime sync: %s", power_source_raw)
        return
    last_synced_hour = _parse_datetime(sync_hour)
    if last_synced_hour is None:
        logger.warning("Invalid Last_synced_hour in loadTime sync: %s", sync_hour)
        return

    logger.info(
        "Load runtime recovery: source=%s missed=%ss since=%s",
        power_source,
        missed_time,
        last_synced_hour,
    )
    runtimes = dict(
        SupplyLoadTimeShare.objects.filter(
            power_source=power_source,
            reading_to__gte=last_synced_hour,
        ).values_list("reading_from", "hourly_run_time")
    )

    hour = last_synced_hour.replace(minute=0, second=0, microsecond=0)
    recovery_hours, recovered_load_runtime = "", ""
    while current_time >= hour:
        recovery_hours += hour.strftime("%Y-%m-%d %H:%M:%S.%f") + ","
        value = runtimes.get(hour)
        recovered_load_runtime += f"{value}," if value is not None else "ERROR404,"
        hour += timedelta(hours=1)

    site_id = get_default_site_id()
    gw_hgw_id = get_home_gateway_hgw_id()
    if site_id is None or gw_hgw_id is None:
        logger.warning("Missing site or gateway id for load runtime recovery topic")
        return
    msg_payload = (
        "Power_source : "
        + power_source_raw
        + "; Recovery_hours : "
        + recovery_hours
        + "; Recovery_load_runtime : "
        + recovered_load_runtime
    )
    client.publish(recovery_load_runtime_topic(site_id, gw_hgw_id), msg_payload, qos=1, retain=False)
    logger.info("Load runtime recovery message sent for power source %s.", power_source)


def handle_sync_message(
    client: mqtt.Client,
    msg: mqtt.MQTTMessage,
    message: str,
    msg_type: list[str],
    msg_subtype: Optional[str],
    site: Optional[object],
    current_time: Optional[datetime] = None,
) -> bool:
    if current_time is None:
        current_time = datetime.now()

    try:
        if msg_subtype == "consumption":
            _recover_consumption(client, message, site, current_time)
        elif msg_subtype == "loadTime":
            _recover_load_time(client, message, current_time)
        else:
            logger.warning("Received an unknown sync message subtype: %s", msg_subtype)
    except Exception:
        logger.exception("Exception in %s sync block", msg_subtype)
    return True
