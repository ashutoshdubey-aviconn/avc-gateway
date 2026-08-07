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
    # Topics: if not explicitly provided in settings, try to derive them from
    # the database (HomeGatewayId and Site). Fall back to a sensible constant.
    default_sync = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state"
    default_recovery = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption"

    SYNC_TOPIC = getattr(settings, "HTTP_RECOVERY_SYNC_TOPIC", None)
    RECOVERY_TOPIC = getattr(settings, "HTTP_RECOVERY_RECOVERY_TOPIC", None)

    if SYNC_TOPIC is None or RECOVERY_TOPIC is None:
        try:
            # Use helpers to get default site id and HomeGateway id
            from wareApp.models import HomeGatewayId
            from wareApp.utils.helpers import (
                get_default_site_id,
                get_home_gateway_hgw_id,
            )

            site_id_val = get_default_site_id()
            hgw = get_home_gateway_hgw_id()

            if site_id_val and hgw:
                derived_sync = f"/Acclivate/iOmniControl/{site_id_val}/{hgw}/in/sync/consumption/state"
                derived_recovery = f"/Acclivate/iOmniControl/{site_id_val}/{hgw}/in/recovery/hourlyConsumption"
                if SYNC_TOPIC is None:
                    SYNC_TOPIC = derived_sync
                if RECOVERY_TOPIC is None:
                    RECOVERY_TOPIC = derived_recovery

            # If mqtt port not explicitly set, try to use monitoring_port from HomeGatewayId
            if getattr(settings, "HTTP_RECOVERY_MQTT_PORT", None) is None:
                try:
                    gw_obj = HomeGatewayId.objects.first()
                    if gw_obj and gw_obj.monitoring_port:
                        MQTT_PORT = int(gw_obj.monitoring_port)
                except Exception:
                    pass
        except Exception:
            # any failure deriving from DB — fall back to defaults
            if SYNC_TOPIC is None:
                SYNC_TOPIC = default_sync
            if RECOVERY_TOPIC is None:
                RECOVERY_TOPIC = default_recovery
    else:
        # both provided by settings
        pass
except Exception:
    # Not running inside Django; fall back to local defaults
    SERVER_API_URL = "https://asem.aviconncorp.com/api/v1/recovery/upload/"
    ODROID_API_URL = "http://127.0.0.1:8000/api/sync/recovery/data/"
    MQTT_PORT = 5003
    MQTT_HOST = "127.0.0.1"
    SYNC_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state"
    RECOVERY_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption"
