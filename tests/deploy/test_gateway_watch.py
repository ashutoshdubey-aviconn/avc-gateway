"""Supervision steps and limits (deploy/gateway/bin/gateway-watch)."""

import importlib.machinery
import importlib.util
import os
from unittest import TestCase, mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
path = os.path.join(ROOT, "deploy/gateway/bin/gateway-watch")
loader = importlib.machinery.SourceFileLoader("gateway_watch", path)
spec = importlib.util.spec_from_loader("gateway_watch", loader)
gw = importlib.util.module_from_spec(spec)
loader.exec_module(gw)

T0 = 1_800_000_000


class Base(TestCase):
    def setUp(self):
        self.actions = []
        self.logs = []
        p = [
            mock.patch.object(gw, "log", side_effect=self.logs.append),
            mock.patch.object(gw, "uptime_min", return_value=600),
            mock.patch.object(gw.Watch, "router_reboot", lambda w, mins: self.actions.append("router")),
        ]
        for x in p:
            x.start()
            self.addCleanup(x.stop)
        self.st = {}

    def watch(self, minute, **conf):
        c = dict(gw.DEFAULTS, **conf)
        w = gw.Watch(c, self.st, T0 + minute * 60)

        def act(key, msg, cmd):
            w.recent(key)
            w.st.setdefault(key, []).append(w.now)
            self.actions.append(cmd[-1] if cmd[0] == "systemctl" else key)
            return True

        w.act = act
        return w


class NetworkTests(Base):
    def run_offline(self, minutes):
        with mock.patch.object(gw.Watch, "online", return_value=False), mock.patch.object(
            gw, "active", return_value="active"
        ):
            for m in range(0, minutes + 1, 5):
                self.watch(m).network()

    def test_steps_in_order_once_each(self):
        self.run_offline(60)
        self.assertEqual(self.actions, ["NetworkManager", "router", "reboot"])

    def test_short_outage_does_nothing(self):
        self.run_offline(5)
        self.assertEqual(self.actions, [])

    def test_back_online_resets(self):
        self.run_offline(15)
        with mock.patch.object(gw.Watch, "online", return_value=True):
            self.watch(20).network()
        self.assertEqual(self.st["offline_since"], 0)
        self.assertTrue(any("network back" in m for m in self.logs))


class RebootLimitTests(Base):
    def test_one_reboot_per_gap(self):
        self.watch(0).reboot("x")
        self.watch(60).reboot("y")
        self.assertEqual(self.actions, ["reboot"])
        self.watch(6 * 60 + 1).reboot("z")
        self.assertEqual(self.actions, ["reboot", "reboot"])

    def test_no_reboot_soon_after_boot(self):
        with mock.patch.object(gw, "uptime_min", return_value=10):
            self.watch(0).reboot("x")
        self.assertEqual(self.actions, [])


class MqttClientTests(Base):
    def check(self, minute, connections):
        line = 'ESTAB 0 0 127.0.0.1:40000 127.0.0.1:5003 users:(("python",pid={},fd=7))'
        out = "\n".join(line.format(p) for p in connections)

        def fake_run(cmd, timeout=60):
            if cmd[:2] == ["systemctl", "show"]:
                return 0, "/system.slice/celery-worker.service\n"
            if cmd[0] == "ss":
                return 0, out
            return 0, ""

        with mock.patch.object(gw, "run", side_effect=fake_run), mock.patch.object(
            gw, "enabled", return_value=True
        ), mock.patch.object(gw, "active", return_value="active"), mock.patch(
            "builtins.open", mock.mock_open(read_data="101\n102\n")
        ):
            self.watch(minute).mqtt_clients()

    def test_two_clients_ok(self):
        self.check(0, [101, 102])
        self.check(5, [101, 102])
        self.assertEqual(self.actions, [])

    def test_restart_after_two_bad_checks_then_reboot_after_three_restarts(self):
        for i in range(8):
            self.check(i * 5, [101])
        self.assertEqual(self.actions, ["celery-worker"] * 3 + ["reboot"])
