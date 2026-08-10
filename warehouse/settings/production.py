from ..settings.base import *  # noqa: F401,F403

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
    default="http://127.0.0.1:8000/api/sync/recovery/data/",
)
HTTP_RECOVERY_MQTT_HOST = config("HTTP_RECOVERY_MQTT_HOST", default="127.0.0.1")
HTTP_RECOVERY_MQTT_PORT = config("HTTP_RECOVERY_MQTT_PORT", default=5003, cast=int)
HTTP_RECOVERY_SYNC_TOPIC = config(
    "HTTP_RECOVERY_SYNC_TOPIC",
    default="/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state",
)
HTTP_RECOVERY_RECOVERY_TOPIC = config(
    "HTTP_RECOVERY_RECOVERY_TOPIC",
    default="/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption",
)
