"""remoteAccess commands (wareApp/gateway/autossh.py)."""

import re
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from wareApp.gateway import autossh


class FakeClient:
    def __init__(self):
        self.sent = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.sent.append((topic, payload, qos))


def gateway():
    return Mock(hgw_id="avc_test_1", connected_to=Mock(id=132), monitoring_port=20001, rssh_port=20002)


@patch.object(autossh.HomeGatewayId.objects, "first", side_effect=gateway)
class RemoteAccessTests(SimpleTestCase):
    def run_cmd(self, message):
        client = FakeClient()
        with patch.object(autossh.subprocess, "run") as run, patch.object(autossh.time, "sleep"), patch.object(
            autossh.subprocess, "check_output", return_value=b"123\n"
        ):
            handled = autossh.handle_remote_access(client, None, message, ["remoteAccess"])
        self.assertTrue(handled)
        return run, client

    def test_restart_reboots_without_password(self, _):
        run, client = self.run_cmd("restart")
        run.assert_called_once_with(["sudo", "-n", "/sbin/reboot"], check=True, timeout=30)
        self.assertEqual(client.sent[-1][1], "Gateway has been restarted.")

    def test_restart_failure_is_reported(self, _):
        client = FakeClient()
        with patch.object(autossh.subprocess, "run", side_effect=OSError("no sudoers rule")):
            autossh.handle_remote_access(client, None, "restart", ["remoteAccess"])
        self.assertIn("failed", client.sent[-1][1])

    def test_stop_kills_only_the_remote_access_tunnel(self, _):
        run, client = self.run_cmd("stop")
        args = run.call_args_list[0][0][0]
        self.assertEqual(args[:2], ["pkill", "-f"])
        pattern = re.compile(args[2])
        self.assertTrue(pattern.search("autossh -M 20001 -fN -R 20002:localhost:22 aviconn@asem1.aviconn.in"))
        # The boot tunnel (systemd autossh-tunnel) must survive a remote "stop".
        self.assertFalse(
            pattern.search("/usr/lib/autossh/autossh -M 20003 -N -R 20004:localhost:22 ubuntu@asem.aviconncorp.com")
        )

    def test_start_runs_remote_tunnel(self, _):
        run, client = self.run_cmd("start_2")
        cmd = run.call_args_list[1][0][0]
        self.assertEqual(cmd[0], "autossh")
        self.assertIn("20002:localhost:22", cmd)
        self.assertEqual(cmd[-1], "aviconn@asem1.aviconn.in")
        self.assertEqual(client.sent[-1][1], "Autossh started successfully.")
