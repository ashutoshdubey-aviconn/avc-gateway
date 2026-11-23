"""HTTP recovery configuration.

Values come from Django settings (each can be overridden by an environment
variable of the same name, see ``warehouse/settings``):

- ``HTTP_RECOVERY_SERVER_API_URL``
- ``HTTP_RECOVERY_ODROID_API_URL``
- ``HTTP_RECOVERY_MQTT_HOST`` / ``HTTP_RECOVERY_MQTT_PORT``
- ``HTTP_RECOVERY_SYNC_TOPIC`` / ``HTTP_RECOVERY_RECOVERY_TOPIC``

Topics are per gateway. Leave the two topic settings empty (the default) and
they are built from this gateway's ``Site`` and ``HomeGatewayId`` rows when
first needed. No database query runs at import time.
"""

from typing import Optional

from django.conf import settings

from wareApp.constants.topics import build_topic

SERVER_API_URL = getattr(
    settings,
    "HTTP_RECOVERY_SERVER_API_URL",
    "https://asem.aviconncorp.com/api/v1/recovery/upload/",
)
ODROID_API_URL = getattr(
    settings,
    "HTTP_RECOVERY_ODROID_API_URL",
    "http://127.0.0.1:8005/api/sync/recovery/data/",
)
MQTT_HOST = getattr(settings, "HTTP_RECOVERY_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(getattr(settings, "HTTP_RECOVERY_MQTT_PORT", 5003))


def _derived_topic(*suffix: str) -> Optional[str]:
    from wareApp.utils.helpers import get_default_site_id, get_home_gateway_hgw_id

    site_id = get_default_site_id()
    hgw_id = get_home_gateway_hgw_id()
    if site_id is None or hgw_id is None:
        return None
    return build_topic(site_id, hgw_id, "in", *suffix)


def get_sync_topic() -> Optional[str]:
    return getattr(settings, "HTTP_RECOVERY_SYNC_TOPIC", None) or _derived_topic("sync", "consumption", "state")


def get_recovery_topic() -> Optional[str]:
    return getattr(settings, "HTTP_RECOVERY_RECOVERY_TOPIC", None) or _derived_topic("recovery", "hourlyConsumption")
