"""Run one of the gateway's MQTT clients in the foreground.

    manage.py run_mqtt --role data      # meter data (was Celery task mqtt_client1)
    manage.py run_mqtt --role control   # remote access + recovery (mqtt_client2)

Meant to run under systemd with Restart=always; no Celery or RabbitMQ needed.
"""

import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run a gateway MQTT client (data or control) in the foreground."

    def add_arguments(self, parser):
        parser.add_argument("--role", choices=["data", "control"], required=True)

    def handle(self, *args, role, **options):
        logging.getLogger(__name__).info("Starting MQTT %s client", role)
        if role == "data":
            from wareApp.mqtt.client1 import start_client
        else:
            from wareApp.mqtt.client2 import start_client
        start_client()
