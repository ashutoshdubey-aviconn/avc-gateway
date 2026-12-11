"""
Apparent energy handler (legacy ``APPARENT`` block of ``mqtt_client1``).

Updates hourly/daily/cumulative consumption like the energy handler but does
not publish anything, matching legacy behaviour.
"""

import logging
import math
from datetime import datetime
from typing import Optional

import paho.mqtt.client as mqtt
from django.db import transaction

from wareApp.energy import reading_guard
from wareApp.energy.meter import apply_consumption, hour_bounds
from wareApp.models import AisleGroup, MeterReadings, SmartEnergyDevices

logger = logging.getLogger(__name__)


def handle_apparent(
    client: mqtt.Client,
    msg: mqtt.MQTTMessage,
    message_for: str,
    msg_type: list[str],
    site: Optional[object],
    current_time: datetime,
    message: str,
    location_id: Optional[int],
) -> bool:
    if "APPARENT" not in msg_type:
        return False
    message = message.strip()
    incoming_meter_reading = reading_guard.parse_reading(message)
    if incoming_meter_reading is None:
        logger.warning("Apparent energy %s: invalid reading %r ignored", message_for, message[:40])
        return True

    device = SmartEnergyDevices.objects.filter(topic=message_for).first()
    if not device:
        return True

    leg_id = device.leg_id
    aisle_groups = AisleGroup.objects.filter(aisle_grp_id=leg_id)
    if not aisle_groups.exists():
        return True

    lower, upper = hour_bounds(current_time)

    with transaction.atomic():
        meter_reading = MeterReadings.objects.select_for_update().filter(reading_of=message_for).first()
        if meter_reading is None:
            MeterReadings.objects.create(
                local_meterId=int(msg_type[4]) if len(msg_type) > 4 and msg_type[4].isdigit() else 0,
                reading_for=0,
                reading_of=str(message_for),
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
        if decision.action not in (reading_guard.COUNT, reading_guard.REBASE, reading_guard.SURGE):
            logger.warning(
                "Apparent energy %s: reading %s vs previous %s: %s, skipped",
                message_for,
                message,
                meter_reading.previous_reading_value,
                decision.action,
            )
            return True
        if decision.action == reading_guard.REBASE:
            logger.warning(
                "Apparent energy %s: meter count moved from %s to %s; re-based",
                message_for,
                meter_reading.previous_reading_value,
                decision.reference_value,
            )

        new_unit_consumption = (incoming_meter_reading - decision.reference_value) / 1000
        apply_consumption(site, aisle_groups, leg_id, new_unit_consumption, current_time, lower, upper)
        MeterReadings.objects.filter(pk=meter_reading.pk).update(
            previous_reading_value=incoming_meter_reading,
            updated_on=current_time,
        )
    return True
