import logging

import paho.mqtt.client as mqtt
import requests

from wareApp.utils.retry import retry

from .config import MQTT_HOST, MQTT_PORT, ODROID_API_URL, SERVER_API_URL, get_sync_topic

# Use module logger so Django's LOGGING or external runner can configure outputs
logger = logging.getLogger(__name__)


class DecodeMessage:
    def to_dict(self, msg_list):
        msg_dict = {}

        for i in msg_list:
            msg = self.strip_message(i).split(":")
            msg_dict.update({self.strip_message(msg[0]): self.strip_message(msg[1])})

        return msg_dict

    def get_message(self, msg_payload: str):
        msg_list = msg_payload.split(",")
        return self.to_dict(msg_list)

    def strip_message(self, message: str):
        return message.strip()


class RecoverDataGateway:
    def __init__(self):
        # Use a requests.Session for connection reuse and better performance
        self.session = requests.Session()

    @retry(attempts=3, delay_seconds=3, exceptions=(requests.exceptions.RequestException,))
    def recover_data_from_odroid(self, url, payload_dict):
        gateway_response = self.session.post(
            url=url,
            json=payload_dict,
            timeout=10,
        )

        gateway_response.raise_for_status()

        return gateway_response

    @retry(attempts=3, delay_seconds=3, exceptions=(requests.exceptions.RequestException,))
    def send_data_to_server(self, server_url, response):
        server_response = self.session.post(
            url=server_url,
            json=response.json(),
            timeout=10,
        )

        server_response.raise_for_status()

        return server_response


decoder = DecodeMessage()
data_recovery = RecoverDataGateway()


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        logger.info("Connected Successfully")
        sync_topic = get_sync_topic()
        client.subscribe(sync_topic, qos=1)
        logger.info("Subscribed to: %s", sync_topic)

    else:
        logger.error("Connection Failed : %s", reason_code)


def on_message(client, userdata, msg):
    message_type = msg.topic.split("/")

    if "sync" in message_type:
        payload = msg.payload.decode()

        payload_dict = decoder.get_message(payload)

        if payload_dict:
            try:
                response = data_recovery.recover_data_from_odroid(
                    ODROID_API_URL,
                    payload_dict,
                )

                logger.info("Recovery API Response : %s", response.json())

                forwarding_response = data_recovery.send_data_to_server(
                    SERVER_API_URL,
                    response,
                )

                if forwarding_response.status_code == 200:
                    logger.info("Recovery Status Code : %s", forwarding_response.status_code)
                    logger.info("Recovery Response : %s", forwarding_response.json())

            except requests.exceptions.RequestException as e:
                logger.exception("HTTP request failed: %s", type(e).__name__)
            except Exception as e:
                logger.exception("Unhandled exception in on_message: %s", type(e).__name__)


def start_subscriber():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

    client.on_connect = on_connect
    client.on_message = on_message

    client.connect(
        MQTT_HOST,
        MQTT_PORT,
        60,
    )

    client.loop_forever()


if __name__ == "__main__":
    try:
        start_subscriber()
    except Exception as e:
        logger.exception("Subscriber crashed: %s", e)
