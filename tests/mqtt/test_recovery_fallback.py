from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from wareApp.gateway import recovery
from wareApp.models import AisleGroup, RecoveryAttempt, Site


class RecoveryFallbackTests(TestCase):
    def test_mqtt_publish_then_fallback_triggers_http_recovery(self):
        # create site and aisle_group
        site = Site.objects.create(site_name="Test Site")
        aisle = AisleGroup.objects.create(site=site, aisle_grp_id=42, aisleGroupName="A1")

        # create a published RecoveryAttempt older than threshold
        attempt = RecoveryAttempt.objects.create(aisle_group=aisle, status="published", attempts=1)
        old_time = timezone.now() - timedelta(seconds=600)
        RecoveryAttempt.objects.filter(pk=attempt.pk).update(requested_at=old_time)

        # prepare message that includes aisle:42
        msg = Mock()
        msg.topic = "/prefix/sync/whatever"

        message = "missed:5, aisle:42"

        # patch RecoverDataGateway to verify HTTP recovery is invoked
        mock_recover_cls = Mock()
        mock_recover_inst = Mock()
        mock_recover_cls.return_value = mock_recover_inst
        mock_recover_inst.recover_data_from_odroid.return_value = Mock()
        forward_resp = Mock()
        forward_resp.json.return_value = {"status": "ok"}
        mock_recover_inst.send_data_to_server.return_value = forward_resp

        with patch("wareApp.gateway.recovery.RecoverDataGateway", mock_recover_cls):
            with patch.object(recovery, "ODROID_API_URL", "http://odroid"):
                with patch.object(recovery, "SERVER_API_URL", "http://server"):
                    res = recovery.handle_sync_message(None, msg, message, ["METER"], "consumption", site)

            assert res is True
            mock_recover_cls.assert_called_once()
            mock_recover_inst.recover_data_from_odroid.assert_called()
            mock_recover_inst.send_data_to_server.assert_called()

            # verify the RecoveryAttempt was updated to http_sent and attempts incremented
            updated = RecoveryAttempt.objects.get(pk=attempt.pk)
            assert updated.status == "http_sent"
            assert updated.attempts == 2

        def test_attempts_threshold_triggers_http_recovery(self):
            site = Site.objects.create(site_name="Test Site 2")
            aisle = AisleGroup.objects.create(site=site, aisle_grp_id=99, aisleGroupName="A2")

            # create a RecoveryAttempt with attempts at threshold
            attempt = RecoveryAttempt.objects.create(aisle_group=aisle, status="published", attempts=3)

            msg = Mock()
            msg.topic = "/prefix/sync/whatever"
            message = "missed:1, aisle:99"

            mock_recover_cls2 = Mock()
            mock_recover_inst2 = Mock()
            mock_recover_cls2.return_value = mock_recover_inst2
            mock_recover_inst2.recover_data_from_odroid.return_value = Mock()
            forward_resp2 = Mock()
            forward_resp2.json.return_value = {"status": "ok"}
            mock_recover_inst2.send_data_to_server.return_value = forward_resp2

            with patch("wareApp.gateway.recovery.RecoverDataGateway", mock_recover_cls2):
                with patch.object(recovery, "ODROID_API_URL", "http://odroid"):
                    with patch.object(recovery, "SERVER_API_URL", "http://server"):
                        res = recovery.handle_sync_message(None, msg, message, ["METER"], "consumption", site)

            assert res is True
            mock_recover_cls2.assert_called_once()
            updated2 = RecoveryAttempt.objects.get(pk=attempt.pk)
            assert updated2.status in ("http_sent", "failed")
