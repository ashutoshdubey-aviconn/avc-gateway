"""
MQTT client 2: control messages (remote access and data recovery sync).

Runs separately from client 1 so a long recovery does not delay meter data.
"""

import paho.mqtt.client as mqtt
from celery.utils.log import get_task_logger

from wareApp.constants.mqtt import (
    BROKER_HOST,
    BROKER_KEEPALIVE,
    BROKER_PORT,
    CLIENT2_ID,
)
from wareApp.mqtt.router import route_control_message

logger = get_task_logger(__name__)


def start_client() -> None:
    def on_connect(client, userdata, flags, reason_code, properties) -> None:
        logger.info("Client 2 connected with result code %s", reason_code)
        if reason_code == 0:
            client.subscribe("/Acclivate/iOmniControl/#")

    def on_message(client, userdata, msg) -> None:
        route_control_message(client, msg)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT2_ID)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.connect_async(BROKER_HOST, BROKER_PORT, BROKER_KEEPALIVE)
    logger.info("MQTT client 2 starting on %s:%s", BROKER_HOST, BROKER_PORT)
    client.loop_forever(retry_first_connection=True)
