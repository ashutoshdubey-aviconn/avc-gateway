"""
MQTT broker constants.

The gateway's local broker listens on 5003 (legacy ``main`` connected to
``127.0.0.1:5003``). Override with ``MQTT_BROKER_HOST`` / ``MQTT_BROKER_PORT``
in Django settings or the environment.
"""

try:
    from django.conf import settings

    BROKER_HOST = getattr(settings, "MQTT_BROKER_HOST", "127.0.0.1")
    BROKER_PORT = int(getattr(settings, "MQTT_BROKER_PORT", 5003))
except Exception:  # settings not configured (standalone scripts)
    BROKER_HOST = "127.0.0.1"
    BROKER_PORT = 5003

BROKER_KEEPALIVE = 60
CLIENT1_ID = "paho_client_1"
CLIENT2_ID = "paho_client_2"
