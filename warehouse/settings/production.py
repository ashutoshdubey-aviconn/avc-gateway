from django.core.exceptions import ImproperlyConfigured

from ..settings.base import *  # noqa: F401,F403

if not SECRET_KEY:  # noqa: F405
    raise ImproperlyConfigured("SECRET_KEY is not set (wh-project/.env)")

# Production defaults (override with environment variables)
DEBUG = config(
    "DEBUG",
    default=False,
    cast=bool,
)

# HTTP recovery settings (override with environment vars in production)
HTTP_RECOVERY_SERVER_API_URL = config(
    "HTTP_RECOVERY_SERVER_API_URL",
    default="https://asem.aviconncorp.com/api/v1/recovery/upload/",
)
HTTP_RECOVERY_ODROID_API_URL = config(
    "HTTP_RECOVERY_ODROID_API_URL",
    default="http://127.0.0.1:8005/api/sync/recovery/data/",
)
HTTP_RECOVERY_MQTT_HOST = config("HTTP_RECOVERY_MQTT_HOST", default="127.0.0.1")
HTTP_RECOVERY_MQTT_PORT = config("HTTP_RECOVERY_MQTT_PORT", default=5003, cast=int)
# Empty = derive from this gateway's Site/HomeGatewayId (see wareApp.http_recovery.config)
HTTP_RECOVERY_SYNC_TOPIC = config("HTTP_RECOVERY_SYNC_TOPIC", default="")
HTTP_RECOVERY_RECOVERY_TOPIC = config("HTTP_RECOVERY_RECOVERY_TOPIC", default="")
