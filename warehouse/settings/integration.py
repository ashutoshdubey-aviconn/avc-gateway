"""Integration test settings that read configuration from the environment."""

import os

from ..settings.base import *  # noqa: F401,F403

SECRET_KEY = os.environ.get("SECRET_KEY", "integration-secret")
DEBUG = os.environ.get("DEBUG", "False") == "True"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "warehouse"),
        "USER": os.environ.get("DB_USER", "aviconn"),
        "PASSWORD": os.environ.get("DB_PASSWORD", "whpass"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}

CELERY_BROKER_URL = os.environ.get(
    "CELERY_BROKER_URL",
    os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672//"),
)

# HTTP recovery values read from environment in integration
HTTP_RECOVERY_SERVER_API_URL = os.environ.get(
    "HTTP_RECOVERY_SERVER_API_URL",
    "https://asem.aviconncorp.com/api/v1/recovery/upload/",
)
HTTP_RECOVERY_ODROID_API_URL = os.environ.get(
    "HTTP_RECOVERY_ODROID_API_URL", "http://127.0.0.1:8000/api/sync/recovery/data/"
)
HTTP_RECOVERY_MQTT_HOST = os.environ.get("HTTP_RECOVERY_MQTT_HOST", "127.0.0.1")
HTTP_RECOVERY_MQTT_PORT = int(os.environ.get("HTTP_RECOVERY_MQTT_PORT", "5003"))
HTTP_RECOVERY_SYNC_TOPIC = os.environ.get(
    "HTTP_RECOVERY_SYNC_TOPIC",
    "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state",
)
HTTP_RECOVERY_RECOVERY_TOPIC = os.environ.get(
    "HTTP_RECOVERY_RECOVERY_TOPIC",
    "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption",
)
