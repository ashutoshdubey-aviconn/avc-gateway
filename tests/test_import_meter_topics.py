import os
import tempfile

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from wareApp.models import AisleGroup, HomeGatewayId, Site, SmartEnergyDevices
from wareApp.utils import helpers

CSV = """MeterName|Topic|Register|ByteOrder|WordOrder
meter10|METER_132_GF_L111_1_1_0|0|Big|Big
meter11|METER_132_GF_L111_1_1_1|11|Big|Big
meter20|METER_132_GF_L114_1_1_0|0|Big|Big
meter21|TOTAL_LOAD_WATTAGE_2|5|Big|Big
"""


class ImportMeterTopicsTests(TestCase):
    def setUp(self):
        HomeGatewayId.objects.all().delete()
        Site.objects.all().delete()
        helpers._cached_default_site_id = None
        self.site = Site.objects.create(id=132, site_name="t", site_type=1)
        for ag in (990001, 990004):
            AisleGroup.objects.create(id=ag, aisle_grp_id=ag, site=self.site, aisleGroupName=f"r{ag}")
        fd, self.path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w") as fh:
            fh.write(CSV)

    def tearDown(self):
        os.unlink(self.path)

    def test_maps_meter_topics_by_leg_and_is_idempotent(self):
        args = ["--csv", self.path, "--leg", "L111:990001", "--leg", "L114:990004"]
        call_command("import_meter_topics", *args)
        call_command("import_meter_topics", *args)
        rows = dict(SmartEnergyDevices.objects.values_list("topic", "leg_id"))
        self.assertEqual(
            rows,
            {"METER_132_GF_L111_1_1_0": 990001, "METER_132_GF_L111_1_1_1": 990001, "METER_132_GF_L114_1_1_0": 990004},
        )
        dev = SmartEnergyDevices.objects.get(topic="METER_132_GF_L114_1_1_0")
        self.assertEqual((dev.associated_site_id, dev.associated_aisle_group_id), (132, 990004))

    def test_requires_every_leg_mapped(self):
        with self.assertRaises(CommandError):
            call_command("import_meter_topics", "--csv", self.path, "--leg", "L111:990001")
