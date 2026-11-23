"""
MQTT client 1: data messages (energy, phase values, source, runtime, load).
"""

import paho.mqtt.client as mqtt
from celery.utils.log import get_task_logger

from wareApp.constants.mqtt import (
    BROKER_HOST,
    BROKER_KEEPALIVE,
    BROKER_PORT,
    CLIENT1_ID,
)
from wareApp.mqtt.router import route_message

logger = get_task_logger(__name__)


def start_client() -> None:
    def on_connect(client, userdata, flags, reason_code, properties) -> None:
        logger.info("Client 1 connected with result code %s", reason_code)
        if reason_code == 0:
            client.subscribe("/asem/aviconn/#")
            client.subscribe("/Acclivate/iOmniControl/#", 1)

    def on_message(client, userdata, msg) -> None:
        route_message(client, msg)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT1_ID)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.connect_async(BROKER_HOST, BROKER_PORT, BROKER_KEEPALIVE)
    logger.info("MQTT client 1 starting on %s:%s", BROKER_HOST, BROKER_PORT)
    client.loop_forever(retry_first_connection=True)
