"""MQTT message routing.

Mirrors the dispatch order of the legacy ``wareApp/tasks.py`` on ``main``:

* ``route_message`` -- data messages, used by client 1 (legacy ``mqtt_client1``):
  meter connection state, energy, phase voltage/current/power factor,
  supply source, load runtime, wattage, wattage load, apparent energy.
* ``route_control_message`` -- control messages, used by client 2 (legacy
  ``mqtt_client2``): remote access (autossh) and data recovery sync.

Both clients subscribe to ``/Acclivate/iOmniControl/#``, so each router only
acts on its own message types. That way a reading is processed exactly once.
"""

import logging
import queue
import threading
from datetime import datetime
from typing import Optional

from django.db import close_old_connections

from wareApp.energy.apparent_enery import handle_apparent
from wareApp.energy.meter import handle_meter_connection, handle_meter_energy
from wareApp.gateway.autossh import handle_remote_access
from wareApp.gateway.recovery import handle_sync_message
from wareApp.load.current import handle_current_message
from wareApp.load.power_factor import handle_power_factor_message
from wareApp.load.runtime import handle_load_time
from wareApp.load.source import handle_source_message
from wareApp.load.voltage import handle_voltage_message
from wareApp.load.wattage import handle_wattage, handle_wattage_load
from wareApp.models import Site
from wareApp.mqtt.topic_parser import normalize_payload, parse_mqtt_topic

logger = logging.getLogger(__name__)

WH_METERING_SITE_TYPE = 1


def _resolve_site(location_id):
    if location_id is None:
        return None
    try:
        return Site.objects.filter(id=location_id).first()
    except Exception:
        logger.exception("Site lookup failed for location %s", location_id)
        return None


def _safe_call(name, func, *args):
    try:
        return func(*args)
    except Exception:
        logger.exception("%s failed", name)
        return True


def route_message(client, msg):
    """Dispatch data messages (legacy ``mqtt_client1``)."""
    parsed = parse_mqtt_topic(getattr(msg, "topic", None))
    msg_type = parsed.get("msg_type") or []
    if not msg_type:
        return None

    message_for = parsed.get("message_for")
    location_id = parsed.get("location_id")
    message = normalize_payload(getattr(msg, "payload", None))

    site = _resolve_site(location_id)
    if site is None:
        logger.debug("Ignoring %s: unknown site %s", getattr(msg, "topic", ""), location_id)
        return None

    current_time = datetime.now()
    is_wh_metering = site.site_type == WH_METERING_SITE_TYPE

    # Meter connection state ("meter_..." topics, lowercase, as in legacy).
    if "meter" in msg_type[0]:
        handled = _safe_call(
            "handle_meter_connection",
            handle_meter_connection,
            client,
            msg,
            message,
            message_for,
            msg_type,
        )
        if handled and message == "Disconnected":
            return None

    if "METER" in msg_type:
        _safe_call(
            "handle_meter_energy",
            handle_meter_energy,
            client,
            msg,
            message,
            message_for,
            msg_type,
            site,
            current_time,
        )
        if is_wh_metering:
            for name, handler in (
                ("handle_voltage_message", handle_voltage_message),
                ("handle_current_message", handle_current_message),
                ("handle_power_factor_message", handle_power_factor_message),
            ):
                if _safe_call(name, handler, client, msg, site, msg_type):
                    break

    if not is_wh_metering:
        return None

    if "SOURCE" in msg_type:
        _safe_call("handle_source_message", handle_source_message, client, msg, site, msg_type, message)
    elif "TIME" in msg_type:
        _safe_call(
            "handle_load_time",
            handle_load_time,
            client,
            msg,
            site,
            msg_type,
            message_for,
            message,
            current_time,
        )
    elif "WATTAGE" in msg_type:
        _safe_call("handle_wattage", handle_wattage, client, msg, msg_type, message)
    elif "WATTAGELOAD" in msg_type:
        _safe_call("handle_wattage_load", handle_wattage_load, client, msg, msg_type, message)
    elif "APPARENT" in msg_type:
        _safe_call(
            "handle_apparent",
            handle_apparent,
            client,
            msg,
            message_for,
            msg_type,
            site,
            current_time,
            message,
            location_id,
        )

    return None


_control_queue: "queue.Queue[tuple]" = queue.Queue()
_control_worker: Optional[threading.Thread] = None
_control_worker_lock = threading.Lock()


def _control_worker_loop() -> None:
    while True:
        name, func, args = _control_queue.get()
        try:
            _safe_call(name, func, *args)
        finally:
            close_old_connections()
            _control_queue.task_done()


def _run_control_job(run_async: bool, name: str, func, *args) -> None:
    """Run a slow control job (recovery, autossh) off the MQTT network thread.

    Both jobs sleep between steps. Running them inside the paho callback would
    stop keepalive pings and the broker would drop the connection. One worker
    thread keeps jobs ordered and limits load on the gateway.
    """
    global _control_worker
    if not run_async:
        _safe_call(name, func, *args)
        return
    with _control_worker_lock:
        if _control_worker is None or not _control_worker.is_alive():
            _control_worker = threading.Thread(target=_control_worker_loop, name="mqtt-control-worker", daemon=True)
            _control_worker.start()
    _control_queue.put((name, func, args))


def route_control_message(client, msg, run_async: bool = True):
    """Dispatch control messages (legacy ``mqtt_client2``)."""
    parsed = parse_mqtt_topic(getattr(msg, "topic", None))
    msg_type = parsed.get("msg_type") or []
    if not msg_type:
        return None

    if "remoteAccess" not in msg_type and "sync" not in msg_type:
        return None

    message = normalize_payload(getattr(msg, "payload", None))
    site = _resolve_site(parsed.get("location_id"))
    if site is None:
        logger.warning("Ignoring control message on %s: unknown site", getattr(msg, "topic", ""))
        return None

    if "remoteAccess" in msg_type:
        _run_control_job(run_async, "handle_remote_access", handle_remote_access, client, msg, message, msg_type)
        return None

    msg_subtype = parsed.get("msg_subtype") or ""
    if "consumption" in msg_subtype:
        msg_subtype = "consumption"
    elif "loadTime" in msg_subtype:
        msg_subtype = "loadTime"
    else:
        logger.warning("Received an unknown sync message subtype: %s", msg_subtype)
        return None

    _run_control_job(
        run_async,
        "handle_sync_message",
        handle_sync_message,
        client,
        msg,
        message,
        msg_type,
        msg_subtype,
        site,
        datetime.now(),
    )
    return None


__all__ = [
    "route_message",
    "route_control_message",
    "handle_meter_connection",
    "handle_meter_energy",
]
