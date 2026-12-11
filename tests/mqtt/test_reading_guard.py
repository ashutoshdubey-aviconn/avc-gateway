"""
Meter jumps, resets and bad values (wareApp/energy/reading_guard.py).

Readings are cumulative Wh; consumption is the difference / 1000 (kWh).
"""

from datetime import datetime, timedelta
from unittest.mock import patch

from django.test import override_settings

from tests.mqtt.test_legacy_parity import DummyClient, DummyMsg, GatewayTestCase
from wareApp.energy import reading_guard
from wareApp.models import AisleGroup, MeterReadings, SmartEnergyDevices
from wareApp.mqtt import router


@override_settings(ENERGY_REBASE_READINGS=3)
class ReadingGuardTests(GatewayTestCase):
    def setUp(self):
        super().setUp()
        reading_guard.reset()
        self.meter = "METER_1_2_L3_4_1_0"
        self.aisle = AisleGroup.objects.create(site=self.site, aisle_grp_id=5, aisleGroupName="A")
        SmartEnergyDevices.objects.create(topic=self.meter, leg_id=5, associated_site=self.site)
        self.topic = f"{self.base}/{self.meter}/state"
        self.now = datetime(2026, 12, 9, 10, 0, 0)
        self.client = DummyClient()

    def tearDown(self):
        reading_guard.reset()
        super().tearDown()

    def store(self, value, seconds_ago=300):
        MeterReadings.objects.create(
            reading_for=0,
            reading_of=self.meter,
            previous_reading_value=str(value),
            updated_on=self.now - timedelta(seconds=seconds_ago),
        )

    def warm_up(self, start=490.0, step=2.5, readings=4, after=300):
        """Stored reading ``start``, then ``readings`` normal steps: the meter learns its steps."""
        self.store(start)
        v = start
        for _ in range(readings):
            v += step
            self.send(v, after=after)
        self.base_total = self.total()
        return v

    def send(self, value, after=300):
        """Send one reading ``after`` seconds after the previous one."""
        self.now += timedelta(seconds=after)
        with patch("wareApp.mqtt.router.datetime") as dt:
            dt.now.return_value = self.now
            router.route_message(self.client, DummyMsg(self.topic, str(value).encode()))

    def reference(self):
        return MeterReadings.objects.get(reading_of=self.meter).previous_reading_value

    def total(self):
        self.aisle.refresh_from_db()
        return self.aisle.cumulative_consumption

    def consumption_messages(self):
        return [p for _, p in self.client.published if p.startswith("Consumption_time_in_sec")]

    def errors(self):
        return [p for _, p in self.client.published if p.startswith("ERROR")]

    # --- first reading -------------------------------------------------------

    def test_first_reading_is_logged_with_its_value(self):
        with self.assertLogs("wareApp.energy.meter", "INFO") as logs:
            self.send(6694.9598)
        self.assertIn("Reference reading set for METER_1_2_L3_4_1_0: 6694.9598", logs.output[0])
        self.assertEqual(self.reference(), "6694.9598")

    def test_first_reading_inf_is_not_stored(self):
        self.send("inf")
        self.assertFalse(MeterReadings.objects.exists())

    # --- invalid values ------------------------------------------------------

    def test_invalid_values_are_ignored_and_logged(self):
        self.store(1000)
        for bad in ("inf", "-inf", "nan", "-5", "abc", "", "7890,5", "0"):
            with self.subTest(bad=bad), self.assertLogs("wareApp.energy.meter", "WARNING"):
                self.send(bad)
        self.assertEqual(self.reference(), "1000")
        self.assertEqual(self.total(), 0)
        self.assertEqual(self.client.published, [])

    def test_spaces_are_stripped(self):
        self.store(1000)
        self.send("  1500  ")
        self.assertEqual(self.reference(), "1500.0")
        self.assertIn("Leg_Meter_Reading :L3_1500,", self.consumption_messages()[0])

    # --- normal readings -----------------------------------------------------

    def test_normal_readings_are_counted(self):
        self.store(1000)
        self.send(1500)
        self.send(1500)
        self.send(2100)
        self.assertAlmostEqual(self.total(), 1.1)
        self.assertEqual(len(self.consumption_messages()), 3)

    def added(self):
        """kWh counted after warm_up()."""
        return self.total() - self.base_total

    def test_long_gap_is_counted(self):
        v = self.warm_up()
        # Gateway offline 2 days, same load: 2.5 Wh per 5 minutes.
        self.send(v + 1440, after=2 * 86400)
        self.assertAlmostEqual(self.added(), 1.44)

    def test_queued_readings_arriving_together_are_counted(self):
        v = self.warm_up()
        for i in (1, 2, 3):
            self.send(v + 2.5 * i, after=1)
        self.assertAlmostEqual(self.added(), 0.0075)

    def test_new_meter_counts_rises_like_legacy_while_learning(self):
        # After a restart a meter has no recent steps yet: a rise is counted.
        self.store(500)
        self.send(600)
        self.assertAlmostEqual(self.total(), 0.1)

    # --- spikes: hold the rise until the next reading ------------------------

    def test_spike_then_normal_readings_user_example(self):
        # 500, 600, 503, 505, 506: the 100 is never counted or sent.
        v = self.warm_up(start=490, step=2.5, readings=4)
        self.assertEqual(v, 500)
        sent = len(self.consumption_messages())
        with self.assertLogs("wareApp.energy.meter", "WARNING") as logs:
            self.send(600)
        self.assertIn("reading 600 held", logs.output[0])
        self.assertEqual(len(self.consumption_messages()), sent)
        self.assertEqual(self.reference(), "500.0")
        with self.assertLogs("wareApp.energy.meter", "WARNING") as logs:
            self.send(503)
        self.assertIn("held reading 600.0 dropped as a spike (meter back at 503)", logs.output[0])
        self.send(505)
        self.send(506)
        self.assertAlmostEqual(self.added(), 0.006)
        self.assertEqual(self.reference(), "506.0")

    def test_repeated_big_steps_keep_holding(self):
        v = self.warm_up()
        self.send(v + 100)
        self.send(v + 150)
        self.send(v + 3)
        self.assertAlmostEqual(self.added(), 0.003)

    def test_decimal_shift_spike_is_dropped(self):
        v = self.warm_up(start=6990, readings=4)
        self.send(v * 100)
        self.send(v + 2.5)
        self.assertAlmostEqual(self.added(), 0.0025)

    def test_two_spikes_that_do_not_rise_steadily_never_rebase(self):
        v = self.warm_up()
        for x in (9_000_000_000, 5_000_000_000, 9_000_000_000, 3_000_000_000):
            self.send(x)
        self.assertEqual(float(self.reference()), v)
        self.assertEqual(self.added(), 0)

    # --- real rises ----------------------------------------------------------

    def test_idle_meter_switched_on_is_counted_after_one_reading(self):
        v = self.warm_up(step=0)  # lights off: no consumption
        self.send(v + 20)  # lights on: held (the meter had no steps)
        self.assertEqual(self.added(), 0)
        with self.assertLogs("wareApp.energy.meter", "WARNING") as logs:
            self.send(v + 40)
        self.assertIn("confirmed as real load", logs.output[0])
        self.assertAlmostEqual(self.added(), 0.04)

    def test_idle_meter_spike_is_dropped(self):
        v = self.warm_up(step=0)
        self.send(v + 100)
        self.send(v)  # back: the 100 is dropped
        self.send(v + 1)  # still idle until now: held one reading
        self.send(v + 2)  # confirmed, counted from v
        self.assertAlmostEqual(self.added(), 0.002)

    def test_sudden_tenfold_load_is_counted_in_full_after_ten_readings(self):
        v = self.warm_up(step=2.5)
        for i in range(1, 10):
            self.send(v + 30 * i)
        self.assertEqual(self.added(), 0)
        self.send(v + 300)
        self.assertAlmostEqual(self.added(), 0.3)
        self.send(v + 330)  # the new level is now normal
        self.assertAlmostEqual(self.added(), 0.33)

    # --- meter count really moved --------------------------------------------

    def test_count_moved_up_is_not_counted(self):
        # Live bench case 9 Dec: count moved up 1239 Wh, then 2-3 Wh per reading.
        v = self.warm_up(start=3832.7409, step=2.5, readings=4, after=18)
        self.send(v + 1239, after=59)
        self.send(v + 1241.3, after=18)
        with self.assertLogs("wareApp.energy.meter", "WARNING") as logs:
            self.send(v + 1244.1, after=19)
        self.assertIn("meter count moved", logs.output[-1])
        self.assertAlmostEqual(self.added(), 0.0051)

    def test_single_low_glitch_is_skipped_and_real_readings_continue(self):
        self.store(8000)
        self.send(12)
        self.assertEqual(len(self.errors()), 1)  # legacy ERROR message still sent
        self.send(8100)
        self.assertAlmostEqual(self.total(), 0.1)

    # --- meter count really moved --------------------------------------------

    def test_meter_restarted_lower_rebases_after_three_steady_readings(self):
        # The 4 Dec bench case: reference 8267.672, meter now counts from 6694.
        self.store(8267.672)
        self.send(6694.9598, after=18)
        self.send(6697.117, after=18)
        self.assertEqual(self.reference(), "8267.672")
        with self.assertLogs("wareApp.energy.meter", "WARNING") as logs:
            self.send(6699.5457, after=18)
        self.assertIn("re-based after 3 steady readings", logs.output[-1])
        # Consumption from the first lower reading to now is counted, not lost.
        self.assertAlmostEqual(self.total(), (6699.5457 - 6694.9598) / 1000)
        self.assertEqual(float(self.reference()), 6699.5457)
        self.assertEqual(len(self.errors()), 2)
        self.send(6702.0258, after=18)
        self.assertAlmostEqual(self.total(), (6702.0258 - 6694.9598) / 1000)

    def test_meter_replaced_higher_rebases_after_three_steady_readings(self):
        v = self.warm_up()
        self.send(50_000_000)
        self.send(50_000_002.5)
        self.send(50_000_005)
        self.assertAlmostEqual(self.added(), 0.005)
        self.assertEqual(self.reference(), "50000005.0")

    def test_stored_inf_reference_heals(self):
        self.store("inf")
        self.send(7000)
        self.send(7010)
        self.send(7020)
        self.assertEqual(self.reference(), "7020.0")
        self.assertAlmostEqual(self.total(), 0.02)

    def test_stuck_lower_value_does_not_rebase(self):
        # A meter repeating the same wrong value is not counting: keep the reference.
        self.store(8000)
        for _ in range(5):
            self.send(12)
        self.assertEqual(self.reference(), "8000")

    def test_normal_reading_cancels_the_suspect_series(self):
        self.store(8000)
        self.send(100)
        self.send(110)
        self.send(8050)  # back to normal
        self.send(120)  # a new series starts at 1, no re-base
        self.assertEqual(self.reference(), "8050.0")
        self.assertAlmostEqual(self.total(), 0.05)

    def test_counts_are_kept_per_meter(self):
        other = "METER_1_2_L4_4_2_0"
        SmartEnergyDevices.objects.create(topic=other, leg_id=5, associated_site=self.site)
        self.store(8000)
        MeterReadings.objects.create(
            reading_for=0, reading_of=other, previous_reading_value="8000", updated_on=self.now
        )
        self.send(100)
        self.topic = f"{self.base}/{other}/state"
        self.send(100)
        self.send(110)
        self.topic = f"{self.base}/{self.meter}/state"
        self.send(110)
        self.assertEqual(self.reference(), "8000")

    @override_settings(ENERGY_REBASE_READINGS=5)
    def test_rebase_count_is_configurable(self):
        self.store(8000)
        for v in (100, 110, 120, 130):
            self.send(v)
        self.assertEqual(self.reference(), "8000")
        self.send(140)
        self.assertEqual(self.reference(), "140.0")


class ReadingGuardUnitTests(GatewayTestCase):
    def test_parse_reading(self):
        self.assertEqual(reading_guard.parse_reading("1e5"), 100000.0)
        self.assertEqual(reading_guard.parse_reading(" 12.5 "), 12.5)
        for bad in ("inf", "nan", "-1", "x", None):
            self.assertIsNone(reading_guard.parse_reading(bad))
