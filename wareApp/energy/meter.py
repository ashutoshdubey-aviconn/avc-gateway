"""
Meter connection state and energy consumption handlers.

Behaviour and published payloads match the legacy ``mqtt_client1`` on ``main``.
"""

import logging
import math
from datetime import datetime, timedelta

import paho.mqtt.client as mqtt
from django.db import transaction
from django.db.models import F

from wareApp.constants.topics import consumption_state_topic
from wareApp.energy import reading_guard
from wareApp.models import (
    AisleGroup,
    DailySiteReading,
    HourlySiteReading,
    MeterReadings,
    Site,
    SmartEnergyDevices,
)
from wareApp.utils.helpers import (
    get_default_site_id,
    get_home_gateway_hgw_id,
    publish_status,
)
from wareApp.utils.payload import build_consumption_payload

logger = logging.getLogger(__name__)


def handle_meter_connection(
    client: mqtt.Client,
    msg: mqtt.MQTTMessage,
    message: str,
    message_for: str,
    msg_type: list[str],
) -> bool:
    if message not in {"Disconnected", "Connected"}:
        return False

    topic = msg.topic
    # Only forward local state topics. Re-publishing a topic we are subscribed
    # to (e.g. an already-forwarded ".../state") would loop forever.
    if "localstate" not in topic and "/asem/" not in topic:
        return True

    topictosend = topic.replace("localstate", "state").replace("asem", "Acclivate")
    if topictosend != topic:
        client.publish(topictosend, message, qos=1, retain=False)
    return True


def hour_bounds(current_time: datetime) -> tuple[datetime, datetime]:
    lower = current_time.replace(minute=0, second=0, microsecond=0)
    upper = current_time.replace(minute=59, second=59, microsecond=0)
    return lower, upper


def apply_consumption(
    site: Site,
    aisle_groups,
    leg_id,
    new_unit_consumption: float,
    current_time: datetime,
    lower: datetime,
    upper: datetime,
) -> None:
    """Add ``new_unit_consumption`` to the hourly, daily and cumulative totals.

    Uses ``F()`` expressions so concurrent writers cannot lose updates.
    """
    hourly_qs = HourlySiteReading.objects.filter(
        associated_Site=site,
        leg_id=leg_id,
        reading_from__gte=lower,
        reading_from__lte=upper,
    )
    if not hourly_qs.update(unit_consumption=F("unit_consumption") + new_unit_consumption):
        HourlySiteReading.objects.create(
            associated_Site=site,
            aisle_group=aisle_groups.first(),
            leg_id=leg_id,
            unit_consumption=new_unit_consumption,
            reading_from=lower,
            reading_to=upper,
        )

    aisle_groups.update(cumulative_consumption=F("cumulative_consumption") + new_unit_consumption)

    daily_qs = DailySiteReading.objects.filter(
        associated_Site=site,
        leg_id=leg_id,
        reading_for=current_time.date(),
    )
    if not daily_qs.update(unit_consumption=F("unit_consumption") + new_unit_consumption):
        DailySiteReading.objects.create(
            associated_Site=site,
            aisle_group=aisle_groups.first(),
            leg_id=leg_id,
            unit_consumption=new_unit_consumption,
            reading_for=current_time.date(),
        )


def handle_meter_energy(
    client: mqtt.Client,
    msg: mqtt.MQTTMessage,
    message: str,
    message_for: str,
    msg_type: list[str],
    site: Site,
    current_time: datetime,
) -> bool:
    if len(msg_type) <= 6 or msg_type[6] != "0":
        return False
    message = message.strip()
    incoming_meter_reading = reading_guard.parse_reading(message)
    if incoming_meter_reading is None:
        logger.warning("Energy %s: invalid reading %r ignored", message_for, message[:40])
        return True

    device = SmartEnergyDevices.objects.filter(topic=message_for).first()
    if not device:
        logger.warning("No SmartEnergyDevices entry for %s", message_for)
        return True

    leg_id = device.leg_id
    aisle_groups = AisleGroup.objects.filter(aisle_grp_id=leg_id)
    if not aisle_groups.exists():
        logger.warning("No AisleGroup for leg id %s", leg_id)
        return True

    site_id = get_default_site_id()
    gw_hgw_id = get_home_gateway_hgw_id()
    if site_id is None or gw_hgw_id is None:
        logger.warning("Missing site or home gateway id for consumption topic")
        return True
    topictosend = consumption_state_topic(site_id, gw_hgw_id)
    lower, upper = hour_bounds(current_time)

    with transaction.atomic():
        meter_reading = MeterReadings.objects.select_for_update().filter(reading_of=message_for).first()
        if meter_reading is None:
            MeterReadings.objects.create(
                local_meterId=int(msg_type[4]) if msg_type[4].isdigit() else 0,
                reading_for=0,
                reading_of=message_for,
                previous_reading_value=str(message),
                updated_on=current_time,
            )
            logger.info("Reference reading set for %s: %s", message_for, message)
            return True

        stored = reading_guard.parse_reading(meter_reading.previous_reading_value)
        decision = reading_guard.check(
            message_for,
            incoming_meter_reading,
            stored if stored is not None else math.nan,
            meter_reading.updated_on,
            current_time,
        )
        if decision.action == reading_guard.INVALID:
            logger.warning("Energy %s: reading %s after %s ignored", message_for, message, stored)
            return True
        if decision.action == reading_guard.LOWER:
            payload = (
                "ERROR!!!  New meter reading for energy of aisle group id "
                + str(leg_id)
                + " is smaller than previous meter reading."
            )
            logger.warning(
                "Energy %s: reading %s is below previous %s, skipped (%d in a row; re-base needs %d rising)",
                message_for,
                message,
                meter_reading.previous_reading_value,
                decision.readings,
                reading_guard.rebase_readings(),
            )
            publish_status(client, topictosend, payload)
            return True
        if decision.action == reading_guard.JUMP:
            logger.warning(
                "Energy %s: reading %s held: rise from %s is much bigger than the meter's recent steps "
                "(%d held; next reading confirms or drops it)",
                message_for,
                message,
                meter_reading.previous_reading_value,
                decision.readings,
            )
            return True
        if decision.discarded is not None:
            logger.warning(
                "Energy %s: held reading %s dropped as a spike (meter back at %s)",
                message_for,
                decision.discarded,
                message,
            )
        if decision.action == reading_guard.SURGE:
            logger.warning(
                "Energy %s: held rise confirmed as real load after %d readings; counted from %s",
                message_for,
                decision.readings,
                decision.reference_value,
            )
        if decision.action == reading_guard.REBASE:
            logger.warning(
                "Energy %s: meter count moved from %s to %s; re-based after %d steady readings",
                message_for,
                meter_reading.previous_reading_value,
                decision.reference_value,
                decision.readings,
            )

        previous_value = decision.reference_value
        new_unit_consumption = (incoming_meter_reading - previous_value) / 1000
        time_difference_in_readings = 0.0
        if decision.reference_time is not None:
            time_difference_in_readings = (current_time - decision.reference_time).total_seconds()

        apply_consumption(site, aisle_groups, leg_id, new_unit_consumption, current_time, lower, upper)
        MeterReadings.objects.filter(pk=meter_reading.pk).update(
            previous_reading_value=incoming_meter_reading,
            updated_on=current_time,
        )

    current_hour = (
        HourlySiteReading.objects.filter(
            associated_Site=site, leg_id=leg_id, reading_from__gte=lower, reading_from__lte=upper
        )
        .values_list("unit_consumption", flat=True)
        .first()
    )
    previous_hour = (
        HourlySiteReading.objects.filter(
            associated_Site=site,
            leg_id=leg_id,
            reading_from__gte=lower - timedelta(hours=1),
            reading_from__lte=upper - timedelta(hours=1),
        )
        .values_list("unit_consumption", flat=True)
        .first()
    )
    gw_total_cumulative = aisle_groups.values_list("cumulative_consumption", flat=True).first()

    payload = build_consumption_payload(
        time_difference_in_readings=time_difference_in_readings,
        new_unit_consumption=new_unit_consumption,
        message_time=current_time,
        leg_meter_reading=f"{msg_type[3]}_{message}",
        current_hour_total=current_hour if current_hour is not None else new_unit_consumption,
        aisle_group_id=leg_id,
        gw_total_cumulative=gw_total_cumulative,
        previous_hour_total=previous_hour if previous_hour is not None else 0.0,
    )
    publish_status(client, topictosend, payload)
    logger.info(
        "Energy %s: reading %s, +%.4f kWh saved for aisle group %s (hour %.4f, total %.4f kWh), published",
        message_for,
        message,
        new_unit_consumption,
        leg_id,
        current_hour if current_hour is not None else new_unit_consumption,
        gw_total_cumulative or 0.0,
    )
    return True
