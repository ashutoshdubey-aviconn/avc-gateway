"""Map the meter topics in the meter reader's CSV to aisle groups.

    manage.py import_meter_topics --leg L111:990001 --leg L112:990002 ...
    manage.py import_meter_topics --csv /home/odroid/pymodbus/newwaveitems.csv --leg ...

Reads ``MeterName|Topic|Register|...`` rows, keeps topics of the form
``METER_<site>_<floor>_<leg>_<meterId>_<instance>_<i>`` and creates one
SmartEnergyDevices row per topic, linked to the aisle group given for its
leg. Incoming readings on those topics are then counted for that aisle
group. Local database only; safe to run again.
"""

import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from wareApp.models import AisleGroup, SmartEnergyDevices
from wareApp.utils.helpers import get_default_site_id

DEFAULT_CSV = "/home/odroid/pymodbus/newwaveitems.csv"


def _leg(value):
    leg, _, aisle = value.partition(":")
    if not leg or not aisle.isdigit():
        raise ValueError(value)
    return leg, int(aisle)


def read_meter_topics(path):
    with open(path, newline="") as fh:
        rows = list(csv.reader(fh, delimiter="|"))
    topics = []
    for row in rows[1:]:
        if len(row) < 2:
            continue
        topic = row[1].strip()
        parts = topic.split("_")
        if parts[0] == "METER" and len(parts) == 7:
            topics.append(topic)
    return topics


class Command(BaseCommand):
    help = "Create meter topic -> aisle group mappings from the meter reader's CSV."

    def add_arguments(self, parser):
        parser.add_argument("--csv", default=DEFAULT_CSV)
        parser.add_argument("--leg", type=_leg, action="append", required=True, metavar="LEG:AISLE_GROUP_ID")

    def handle(self, *args, **o):
        legs = dict(o["leg"])
        topics = read_meter_topics(o["csv"])
        if not topics:
            raise CommandError(f"No METER_ topics found in {o['csv']}")

        missing_legs = sorted({t.split("_")[3] for t in topics} - set(legs))
        if missing_legs:
            raise CommandError(f"No --leg given for: {', '.join(missing_legs)}")

        groups = {g.aisle_grp_id: g for g in AisleGroup.objects.filter(aisle_grp_id__in=legs.values())}
        unknown = sorted(set(legs.values()) - set(groups))
        if unknown:
            raise CommandError(f"Aisle groups not in the local database: {unknown}")

        site_id = get_default_site_id()
        with transaction.atomic():
            for topic in topics:
                aisle_id = legs[topic.split("_")[3]]
                SmartEnergyDevices.objects.update_or_create(
                    topic=topic,
                    defaults={
                        "associated_site_id": site_id,
                        "associated_aisle_group": groups[aisle_id],
                        "device_type": 1,
                        "leg_id": aisle_id,
                    },
                )
        self.stdout.write(f"Mapped {len(topics)} topics on {len(legs)} legs to aisle groups")
