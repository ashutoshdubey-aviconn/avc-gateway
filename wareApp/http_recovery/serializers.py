from rest_framework import serializers


class RecoveryRequestSerializer(serializers.Serializer):
    Aisle_grp = serializers.IntegerField()
    Last_Synced_hour = serializers.CharField()
