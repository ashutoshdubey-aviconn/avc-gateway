from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from wareApp.models import AisleGroup, HomeGatewayId, Site
from wareApp.utils import helpers
from wareApp.utils.helpers import get_default_site_id, get_home_gateway_hgw_id

ARGS = [
    "--customer-id", "4", "--site-id", "189", "--site-name", "Office_Testing_Gtway",
    "--site-type", "2", "--location", "GGN", "--hgw-id", "avc_test_000189_1",
    "--rssh-port", "40353", "--monitoring-port", "40352",
    "--aisle-group", "820:meter1:0", "--aisle-group", "821:meter2:0",
    "--aisle-group", "990001:ColdRoom12",
]  # fmt: skip


class ProvisionGatewayTests(TestCase):
    def setUp(self):
        HomeGatewayId.objects.all().delete()
        Site.objects.all().delete()
        helpers._cached_default_site_id = None
        helpers._cached_home_gateway_id = None

    def test_provisions_and_is_idempotent(self):
        call_command("provision_gateway", *ARGS)
        call_command("provision_gateway", *ARGS)
        self.assertEqual(Site.objects.count(), 1)
        self.assertEqual(HomeGatewayId.objects.count(), 1)
        self.assertEqual(get_default_site_id(), 189)
        self.assertEqual(get_home_gateway_hgw_id(), "avc_test_000189_1")
        self.assertFalse(Site.objects.get(id=189).customer.has_usable_password())
        ag = AisleGroup.objects.get(aisle_grp_id=820)
        self.assertEqual((ag.id, ag.site_id, ag.aisleGroupName, ag.power_source), (820, 189, "meter1", 0))
        self.assertTrue(ag.is_this_power_source)
        self.assertEqual(AisleGroup.objects.count(), 3)
        room = AisleGroup.objects.get(id=990001)
        self.assertEqual((room.aisleGroupName, room.power_source, room.is_this_power_source), ("ColdRoom12", 0, False))

    def test_refuses_to_overwrite_other_site_without_replace(self):
        Site.objects.create(id=7, site_name="other")
        with self.assertRaises(CommandError):
            call_command("provision_gateway", *ARGS)
        call_command("provision_gateway", *ARGS, "--replace")
        self.assertEqual(list(Site.objects.values_list("id", flat=True)), [189])
