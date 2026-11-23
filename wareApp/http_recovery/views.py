"""HTTP recovery API: hourly consumption for one aisle group since a given hour."""

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from wareApp.models import AisleGroup, HomeGatewayId, HourlySiteReading, Site

from .config import get_recovery_topic
from .serializers import RecoveryRequestSerializer
from .subscribers import DecodeMessage

logger = logging.getLogger(__name__)


class GetHourlyRecoveryData(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def _build_hour_response(self):
        return {}

    def _build_cumulative_response(self, aisle_group_id):
        response = AisleGroup.objects.filter(id=aisle_group_id).values("site_id", "cumulative_consumption").first()

        if response is None:
            return None

        try:
            site = Site.objects.get(id=response["site_id"])
        except Site.DoesNotExist:
            return None

        homegateway_id = HomeGatewayId.objects.filter(connected_to=site).values_list("hgw_id", flat=True).first()

        return [response["site_id"], response["cumulative_consumption"], homegateway_id]

    def _build_api_response(self, recovery, aisle_group_id):
        _api_response = {aisle_group_id: {}}

        for i in recovery:
            _date = i["reading_from"].date().strftime("%Y-%m-%d")
            _time = i["reading_from"].time().strftime("%H:00")

            if _date not in _api_response[aisle_group_id]:
                _api_response[aisle_group_id][_date] = self._build_hour_response()

            _api_response[aisle_group_id][_date][_time] = i.get("unit_consumption")

        return _api_response

    def _build_date_response(self, last_synced_date, last_synced_time):
        decoder = DecodeMessage()

        sync_date = decoder.strip_message(last_synced_date).split("-")
        sync_time = decoder.strip_message(last_synced_time).split(":")

        naive = datetime(
            year=int(sync_date[0]),
            month=int(sync_date[1]),
            day=int(sync_date[2]),
            hour=int(sync_time[0]),
            minute=0,
            second=0,
        )

        # Must match timezone.now(): naive when USE_TZ=False (this project),
        # aware otherwise. Mixing the two raises TypeError on comparison.
        if settings.USE_TZ:
            return timezone.make_aware(naive, timezone.get_current_timezone())
        return naive

    def post(self, request):
        try:
            # Validate input using shared DRF serializer
            serializer = RecoveryRequestSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)

            aisle_group_id = serializer.validated_data.get("Aisle_grp")
            last_synced_date, last_synced_hour = serializer.validated_data.get("Last_Synced_hour").split(" ")

            sync_date_time = self._build_date_response(last_synced_date, last_synced_hour)

            # current time - 1 hour (use timezone-aware now)
            till_date = timezone.now() - timedelta(hours=1)

            till_date = till_date.replace(minute=59, second=59, microsecond=999999)

            if sync_date_time <= till_date:
                try:
                    aisle_group = AisleGroup.objects.get(id=aisle_group_id)
                except AisleGroup.DoesNotExist:
                    return Response(
                        {"status": 404, "message": "AisleGroup not found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                recovery = (
                    HourlySiteReading.objects.filter(
                        aisle_group=aisle_group,
                        reading_from__gte=sync_date_time,
                        reading_to__lte=till_date,
                    )
                    .values("aisle_group_id", "reading_from", "unit_consumption")
                    .order_by("reading_from")
                )

                cumulative_consumption = self._build_cumulative_response(aisle_group_id)

                if recovery.exists() and cumulative_consumption is not None:
                    _api_response = self._build_api_response(recovery, aisle_group_id)

                    return Response(
                        {
                            "status": 200,
                            "Recovery Payload": [
                                get_recovery_topic(),
                                cumulative_consumption[0],
                                cumulative_consumption[2],
                                _api_response,
                                cumulative_consumption[1],
                            ],
                        },
                        status=status.HTTP_200_OK,
                    )

                else:
                    return Response(
                        {
                            "status": 404,
                            "response": "No hourly data for given sync datetime",
                        },
                        status=status.HTTP_404_NOT_FOUND,
                    )

            else:
                return Response(
                    {"status": 400, "message": "Invalid Recovery Dates"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        except Exception:
            logger.exception("Unhandled error in GetHourlyRecoveryData.post")
            return Response(
                {"status": 500, "message": "Internal server error"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
