"""HTTP recovery configuration.

Values are sourced from Django settings when available. Use these setting
names to customize in each environment:

- `HTTP_RECOVERY_SERVER_API_URL`
- `HTTP_RECOVERY_ODROID_API_URL`
- `HTTP_RECOVERY_MQTT_HOST`
- `HTTP_RECOVERY_MQTT_PORT`
- `HTTP_RECOVERY_SYNC_TOPIC`
- `HTTP_RECOVERY_RECOVERY_TOPIC`

If Django settings are not available (scripts run standalone), sensible
defaults are used.
"""

try:
    from django.conf import settings

    SERVER_API_URL = getattr(
        settings,
        "HTTP_RECOVERY_SERVER_API_URL",
        "https://asem.aviconncorp.com/api/v1/recovery/upload/",
    )
    ODROID_API_URL = getattr(
        settings,
        "HTTP_RECOVERY_ODROID_API_URL",
        "http://127.0.0.1:8000/api/sync/recovery/data/",
    )
    MQTT_PORT = getattr(settings, "HTTP_RECOVERY_MQTT_PORT", 5003)
    MQTT_HOST = getattr(settings, "HTTP_RECOVERY_MQTT_HOST", "127.0.0.1")
    SYNC_TOPIC = getattr(
        settings,
        "HTTP_RECOVERY_SYNC_TOPIC",
        "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state",
    )
    RECOVERY_TOPIC = getattr(
        settings,
        "HTTP_RECOVERY_RECOVERY_TOPIC",
        "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption",
    )
except Exception:
    # Not running inside Django; fall back to local defaults
    SERVER_API_URL = "https://asem.aviconncorp.com/api/v1/recovery/upload/"
    ODROID_API_URL = "http://127.0.0.1:8000/api/sync/recovery/data/"
    MQTT_PORT = 5003
    MQTT_HOST = "127.0.0.1"
    SYNC_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state"
    RECOVERY_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption"
