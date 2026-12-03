"""
Regression tests: behaviour must match the legacy ``wareApp/tasks.py`` on ``main``.

Topic layout: /<prefix>/<app>/<site>/<gw>/<dir>/<message_for>/<subtype>
"""

from datetime import datetime, timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import resolve

from wareApp.models import (
    AisleGroup,
    DailySiteReading,
    HomeGatewayId,
    HourlySiteReading,
    MeterReadings,
    Site,
    SiteLoadPower,
    SmartEnergyDevices,
    SupplyLoadTimeShare,
    User,
)
from wareApp.mqtt import router
from wareApp.mqtt.topic_parser import parse_mqtt_topic
from wareApp.utils import helpers


class DummyClient:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload))


class DummyMsg:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload


def _reset_helper_cache():
    helpers._cached_default_site_id = None
    helpers._cached_home_gateway_id = None


class GatewayTestCase(TestCase):
    def setUp(self):
        _reset_helper_cache()
        # Migration 0004 seeds an "office" site/gateway; a gateway has exactly one.
        HomeGatewayId.objects.all().delete()
        Site.objects.all().delete()
        self.user = User.objects.create(username="parity")
        self.site = Site.objects.create(site_name="wh", site_type=1, customer=self.user)
        HomeGatewayId.objects.create(hgw_id="HGW1", connected_to=self.site)
        self.base = f"/Acclivate/iOmniControl/{self.site.id}/HGW1/out"

    def tearDown(self):
        _reset_helper_cache()


class TopicParserTests(TestCase):
    def test_meter_topic(self):
        p = parse_mqtt_topic("/Acclivate/iOmniControl/7/HGW1/out/METER_1_2_L3_4_1_0/state")
        self.assertEqual(p["location_id"], 7)
        self.assertEqual(p["gateway_id"], "HGW1")
        self.assertEqual(p["message_for"], "METER_1_2_L3_4_1_0")
        self.assertEqual(p["msg_type"], ["METER", "1", "2", "L3", "4", "1", "0"])
        self.assertEqual(p["msg_subtype"], "state")

    def test_control_topics_without_underscore(self):
        # Previously parsed to msg_type == [] and silently dropped.
        sync = parse_mqtt_topic("/Acclivate/iOmniControl/7/HGW1/in/sync/consumption/state")
        self.assertEqual(sync["msg_type"], ["sync"])
        self.assertEqual(sync["msg_subtype"], "consumption")
        remote = parse_mqtt_topic("/Acclivate/iOmniControl/7/HGW1/in/remoteAccess/set")
        self.assertEqual(remote["msg_type"], ["remoteAccess"])

    def test_numeric_gateway_id_not_used_as_location(self):
        p = parse_mqtt_topic("/Acclivate/iOmniControl/7/12345/out/METER_1/state")
        self.assertEqual(p["location_id"], 7)


class EnergyTests(GatewayTestCase):
    def setUp(self):
        super().setUp()
        self.message_for = "METER_1_2_L3_4_1_0"
        self.aisle = AisleGroup.objects.create(site=self.site, aisle_grp_id=5, aisleGroupName="A")
        SmartEnergyDevices.objects.create(topic=self.message_for, leg_id=5, associated_site=self.site)
        MeterReadings.objects.create(
            reading_for=0,
            reading_of=self.message_for,
            previous_reading_value="1000",
            updated_on=datetime.now() - timedelta(seconds=60),
        )
        self.topic = f"{self.base}/{self.message_for}/state"

    def test_energy_updates_totals_and_publishes_full_payload(self):
        client = DummyClient()
        router.route_message(client, DummyMsg(self.topic, b"3000"))

        hourly = HourlySiteReading.objects.get(leg_id="5")
        self.assertAlmostEqual(hourly.unit_consumption, 2.0)
        self.assertAlmostEqual(DailySiteReading.objects.get(leg_id="5").unit_consumption, 2.0)
        self.aisle.refresh_from_db()
        self.assertAlmostEqual(self.aisle.cumulative_consumption, 2.0)
        self.assertEqual(MeterReadings.objects.get(reading_of=self.message_for).previous_reading_value, "3000.0")

        self.assertEqual(len(client.published), 1)
        topic, payload = client.published[0]
        self.assertEqual(topic, f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/consumption/state")
        fields = [f.split(" :")[0] for f in payload.split(",")]
        self.assertEqual(
            fields,
            [
                "Consumption_time_in_sec",
                "Unit_consumption",
                "saving",
                "Message_time",
                "Leg_Meter_Reading",
                "Current_Hour_total_consumption",
                "AisleGrp_id",
                "GW_Total_Cumulative",
                "Previous_hour_total_consumption",
                "Rc",
            ],
        )
        self.assertIn("Leg_Meter_Reading :L3_3000", payload)
        self.assertIn("AisleGrp_id :5", payload)
        self.assertIn("GW_Total_Cumulative :2.0", payload)

    def test_second_reading_accumulates(self):
        client = DummyClient()
        router.route_message(client, DummyMsg(self.topic, b"3000"))
        router.route_message(client, DummyMsg(self.topic, b"4000"))
        self.assertAlmostEqual(HourlySiteReading.objects.get(leg_id="5").unit_consumption, 3.0)
        self.aisle.refresh_from_db()
        self.assertAlmostEqual(self.aisle.cumulative_consumption, 3.0)

    def test_control_router_ignores_energy(self):
        # Client 2 also receives these topics; it must not count them again.
        router.route_control_message(DummyClient(), DummyMsg(self.topic, b"3000"), run_async=False)
        self.assertFalse(HourlySiteReading.objects.exists())


class DataRoutingTests(GatewayTestCase):
    def test_voltage_updates_phase(self):
        SiteLoadPower.objects.create(Associated_Site=self.site, Meter_Number=4, Status="ON")
        router.route_message(DummyClient(), DummyMsg(f"{self.base}/METER_1_2_L3_4_2_2/state", b"231.5"))
        self.assertEqual(SiteLoadPower.objects.get(Meter_Number=4).y_volt, 231.5)

    def test_wattage_updates_load(self):
        SiteLoadPower.objects.create(Associated_Site=self.site, Meter_Number=3, Status="ON")
        router.route_message(DummyClient(), DummyMsg(f"{self.base}/X_Y_Z_3_WATTAGE/state", b"55"))
        self.assertEqual(SiteLoadPower.objects.get(Meter_Number=3).Site_Total_Load, 55.0)

    def test_non_metering_site_skips_wh_metering_handlers(self):
        self.site.site_type = 2
        self.site.save()
        SiteLoadPower.objects.create(Associated_Site=self.site, Meter_Number=3, Status="ON")
        router.route_message(DummyClient(), DummyMsg(f"{self.base}/X_Y_Z_3_WATTAGE/state", b"55"))
        self.assertIsNone(SiteLoadPower.objects.get(Meter_Number=3).Site_Total_Load)

    def test_unknown_site_is_ignored(self):
        router.route_message(DummyClient(), DummyMsg("/Acclivate/iOmniControl/999/HGW1/out/X_3_WATTAGE/s", b"1"))

    def test_connection_state_forwarded_once(self):
        client = DummyClient()
        local = f"/asem/aviconn/{self.site.id}/HGW1/out/meter_1/localstate"
        router.route_message(client, DummyMsg(local, b"Connected"))
        self.assertEqual(client.published, [(f"/Acclivate/aviconn/{self.site.id}/HGW1/out/meter_1/state", "Connected")])

        # An already-forwarded state topic must not be re-published (loop).
        client2 = DummyClient()
        router.route_message(client2, DummyMsg(f"{self.base}/meter_1/state", b"Connected"))
        self.assertEqual(client2.published, [])


class ControlRoutingTests(GatewayTestCase):
    def test_sync_consumption_dispatched(self):
        with patch.object(router, "handle_sync_message") as handler:
            router.route_control_message(
                DummyClient(),
                DummyMsg(f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/sync/consumption/state", b"x"),
                run_async=False,
            )
        handler.assert_called_once()
        self.assertEqual(handler.call_args.args[4], "consumption")

    def test_remote_access_dispatched(self):
        with patch.object(router, "handle_remote_access") as handler:
            router.route_control_message(
                DummyClient(),
                DummyMsg(f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/remoteAccess/set", b"stop_0"),
                run_async=False,
            )
        handler.assert_called_once()

    def test_data_router_ignores_control(self):
        with patch.object(router, "handle_sync_message") as handler:
            router.route_message(
                DummyClient(),
                DummyMsg(f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/sync/consumption/state", b"x"),
            )
        handler.assert_not_called()


class RecoveryTests(GatewayTestCase):
    def test_consumption_recovery_publishes_daily_and_hourly(self):
        from wareApp.gateway.recovery import handle_sync_message

        AisleGroup.objects.create(site=self.site, aisle_grp_id=5, aisleGroupName="A", cumulative_consumption=9.5)
        now = datetime(2026, 11, 23, 12, 30)
        HourlySiteReading.objects.create(
            associated_Site=self.site,
            leg_id="5",
            unit_consumption=1.25,
            reading_from=datetime(2026, 11, 23, 11, 0),
            reading_to=datetime(2026, 11, 23, 11, 59, 59),
        )
        client = DummyClient()
        handle_sync_message(
            client, None, "missed:10,aisle_group:5,last_entry:2026-11-23 11", ["sync"], "consumption", self.site, now
        )
        prefix = f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/recovery/"
        self.assertEqual(
            client.published,
            [
                (
                    prefix + "dailyConsumption//state",
                    "Aisle_group_id : 5; Recovery_Dates : 2026-11-23,; Unit_consumptions : ERROR404,"
                    "; GW_Total_cumulative : 9.5",
                ),
                (
                    prefix + "hourlyConsumption",
                    "Aisle_group_id : 5; Recovery_Hours : 2026-11-23 11:00:00.000000,2026-11-23 12:00:00.000000,"
                    "; Unit_consumptions : 1.25,ERROR404,; GW_total_cumulative : 9.5",
                ),
            ],
        )

    def test_load_time_recovery_restored(self):
        from wareApp.gateway.recovery import handle_sync_message

        SupplyLoadTimeShare.objects.create(
            site=self.site,
            power_source=1,
            hourly_run_time=42,
            reading_from=datetime(2026, 11, 23, 10, 0),
            reading_to=datetime(2026, 11, 23, 10, 59, 59),
        )
        client = DummyClient()
        message = (
            "Power_source : 1, Missed_consumption_time_in_secs : 60, Last_synced_hour : 2026-11-23 10:00:00.000000"
        )
        handle_sync_message(client, None, message, ["sync"], "loadTime", self.site, datetime(2026, 11, 23, 11, 15))
        self.assertEqual(len(client.published), 1)
        topic, payload = client.published[0]
        self.assertTrue(topic.endswith("/in/recovery/loadRuntime"))
        self.assertIn("Recovery_load_runtime : 42,ERROR404,", payload)


@override_settings(USE_TZ=False, HTTP_RECOVERY_RECOVERY_TOPIC="")
class HttpRecoveryEndpointTests(GatewayTestCase):
    def test_url_is_routed(self):
        self.assertEqual(resolve("/api/sync/recovery/data/").func.view_class.__name__, "GetHourlyRecoveryData")

    def test_post_returns_hourly_data(self):
        aisle = AisleGroup.objects.create(site=self.site, aisle_grp_id=5, aisleGroupName="A", cumulative_consumption=3)
        start = (datetime.now() - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
        HourlySiteReading.objects.create(
            associated_Site=self.site,
            aisle_group=aisle,
            leg_id="5",
            unit_consumption=0.5,
            reading_from=start,
            reading_to=start.replace(minute=59, second=59),
        )
        resp = Client().post(
            "/api/sync/recovery/data/",
            {"Aisle_grp": aisle.id, "Last_Synced_hour": start.strftime("%Y-%m-%d %H:00")},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        payload = resp.json()["Recovery Payload"]
        self.assertEqual(payload[0], f"/Acclivate/iOmniControl/{self.site.id}/HGW1/in/recovery/hourlyConsumption")
