import importlib.util
import os
import sys
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

# Load the task module directly from its file to avoid package name collision
repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
module_path = os.path.join(repo_root, "wareApp", "celery_tasks", "gateway_monitor.py")
spec = importlib.util.spec_from_file_location("gateway_monitor", module_path)
gateway_monitor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gateway_monitor
spec.loader.exec_module(gateway_monitor)


class GatewayMonitorTaskTests(SimpleTestCase):
    def test_no_alert_when_temperature_below_threshold(self):
        # Arrange: sensor values below threshold
        with patch.object(gateway_monitor.ReadGatewayStatus, "read_temperature", return_value=40), patch.object(
            gateway_monitor.ReadGatewayStatus,
            "read_all_cpu_frequency",
            return_value={"CPU_0": 1.0},
        ), patch.object(gateway_monitor.ReadGatewayStatus, "read_fan_pwm", return_value=120), patch.object(
            gateway_monitor.ResponseAPI, "trigger_server_email_service"
        ) as mock_api:
            # Act: call underlying function to avoid Celery apply/async behavior
            fn = getattr(
                gateway_monitor.check_gateway_temperature,
                "__wrapped__",
                gateway_monitor.check_gateway_temperature,
            )
            fn()

            # Assert: API should not be called
            mock_api.assert_not_called()

    def test_alert_triggered_when_temperature_exceeds_threshold(self):
        # Arrange: sensor values above threshold
        mock_resp = Mock()
        mock_resp.status_code = 200
        with patch.object(gateway_monitor.ReadGatewayStatus, "read_temperature", return_value=90), patch.object(
            gateway_monitor.ReadGatewayStatus,
            "read_all_cpu_frequency",
            return_value={"CPU_0": 1.0},
        ), patch.object(gateway_monitor.ReadGatewayStatus, "read_fan_pwm", return_value=200), patch.object(
            gateway_monitor.ResponseAPI,
            "trigger_server_email_service",
            return_value=mock_resp,
        ) as mock_api:
            fn = getattr(
                gateway_monitor.check_gateway_temperature,
                "__wrapped__",
                gateway_monitor.check_gateway_temperature,
            )
            fn()

            # Assert: API should be called once
            mock_api.assert_called_once()
