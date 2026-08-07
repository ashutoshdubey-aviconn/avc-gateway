from django.urls import path

from .views import GetHourlyRecoveryData

urlpatterns = [
    path("sync/recovery/data/", GetHourlyRecoveryData.as_view()),
]
