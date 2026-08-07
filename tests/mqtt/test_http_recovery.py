from django.test import SimpleTestCase

from wareApp.http_recovery.serializers import RecoveryRequestSerializer


class RecoverySerializerTests(SimpleTestCase):
    def test_valid_payload(self):
        data = {"Aisle_grp": 1, "Last_Synced_hour": "2026-08-07 13:00"}
        serializer = RecoveryRequestSerializer(data=data)
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["Aisle_grp"], 1)

    def test_invalid_payload_missing_fields(self):
        data = {"Aisle_grp": 1}
        serializer = RecoveryRequestSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn("Last_Synced_hour", serializer.errors)

    def test_invalid_payload_wrong_type(self):
        data = {"Aisle_grp": "not-an-int", "Last_Synced_hour": "2026-08-07 13:00"}
        serializer = RecoveryRequestSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn("Aisle_grp", serializer.errors)
