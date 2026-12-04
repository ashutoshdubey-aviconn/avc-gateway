"""Run the gateway's MQTT clients in the foreground.

    manage.py run_mqtt --role all       # both clients in one process (default service)
    manage.py run_mqtt --role data      # meter data only (was Celery task mqtt_client1)
    manage.py run_mqtt --role control   # remote access + recovery only (mqtt_client2)

Meant to run under systemd with Restart=always; no Celery or RabbitMQ needed.
With --role all, if either client stops, the process exits so systemd
restarts both.
"""

import logging
import os
import threading

from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the gateway MQTT clients (data, control or all) in the foreground."

    def add_arguments(self, parser):
        parser.add_argument("--role", choices=["all", "data", "control"], default="all")

    def handle(self, *args, role, **options):
        from wareApp.mqtt.client1 import start_client as start_data
        from wareApp.mqtt.client2 import start_client as start_control

        logger.info("Starting MQTT %s client(s)", role)
        if role == "data":
            start_data()
            return
        if role == "control":
            start_control()
            return

        stopped = threading.Event()

        def run(name, target):
            try:
                target()
            except BaseException:
                logger.exception("MQTT %s client crashed", name)
            finally:
                logger.error("MQTT %s client stopped; exiting so systemd restarts the service", name)
                stopped.set()

        for name, target in (("data", start_data), ("control", start_control)):
            threading.Thread(target=run, args=(name, target), name=f"mqtt-{name}", daemon=True).start()
        stopped.wait()
        os._exit(1)
