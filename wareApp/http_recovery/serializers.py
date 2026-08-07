from rest_framework import serializers

from wareApp.models import TemperatureSystem


class TemperatureSerializer(serializers.ModelSerializer):
    class Meta:
        model = TemperatureSystem
        fields = "__all__"


class RecoveryRequestSerializer(serializers.Serializer):
    Aisle_grp = serializers.IntegerField()
    Last_Synced_hour = serializers.CharField()
