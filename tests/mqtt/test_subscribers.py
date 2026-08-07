import sys
from types import ModuleType
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

# Provide a minimal fake `tenacity` module so tests don't require the package.
if "tenacity" not in sys.modules:
    _ten = ModuleType("tenacity")

    def _retry(*a, **k):
        def _dec(f):
            return f

        return _dec

    _ten.retry = _retry
    _ten.retry_if_exception_type = lambda *a, **k: None
    _ten.stop_after_attempt = lambda *a, **k: None
    _ten.wait_fixed = lambda *a, **k: None
    sys.modules["tenacity"] = _ten

from wareApp.http_recovery import subscribers


class SubscribersTests(SimpleTestCase):
    @patch("requests.Session.post")
    def test_recover_data_from_odroid_uses_session_post(self, mock_post):
        # Arrange
        mock_response = Mock()
        mock_response.json.return_value = {"ok": True}
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        gateway = subscribers.RecoverDataGateway()
        url = "http://example.local/recover"
        payload = {"A": 1}

        # Act
        resp = gateway.recover_data_from_odroid(url, payload)

        # Assert
        mock_post.assert_called()
        called_args, called_kwargs = mock_post.call_args
        # verify url and json were passed
        assert called_kwargs.get("url") == url
        assert called_kwargs.get("json") == payload
        assert resp is mock_response

    def test_on_message_invokes_recover_and_forward(self):
        # Arrange
        msg = Mock()
        msg.topic = "/some/prefix/sync/something"
        msg.payload = b"k1:1,k2:2"

        recover_mock = Mock()
        recover_resp = Mock()
        recover_resp.json.return_value = {"data": 123}
        recover_mock.return_value = recover_resp

        forward_mock = Mock()
        forward_resp = Mock()
        forward_resp.status_code = 200
        forward_resp.json.return_value = {"status": "ok"}
        forward_mock.return_value = forward_resp

        with patch.object(subscribers.data_recovery, "recover_data_from_odroid", recover_mock):
            with patch.object(subscribers.data_recovery, "send_data_to_server", forward_mock):
                # Act
                subscribers.on_message(None, None, msg)

        # Assert
        recover_mock.assert_called_once()
        forward_mock.assert_called_once()
