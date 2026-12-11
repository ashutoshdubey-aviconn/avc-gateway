"""
Celery tasks for the Phase 1 gateway (N2+): the two MQTT clients.

As in legacy ``main``, each client is one never-ending task on its own queue
(``mqtt_client1`` on queue1, ``mqtt_client2`` on queue2). What changed:

* When the worker starts, both queues are emptied and each task is queued
  exactly once (``worker_ready``). A restart never leaves a client missing,
  and no second copy waits unacked in the worker.
* If a client stops (exception or loop end), its task queues itself again
  after ``RESTART_SECONDS``, so the client comes back without a worker restart.
* If the process running a client dies (killed, out of memory), the worker
  reports the task as lost (``task_failure``) and it is queued again too.
  Messages are acked on receipt, so a RabbitMQ restart never hands a second
  copy of a running client to the worker.

Run by the ``celery-worker`` systemd unit:
    celery -A warehouse worker -Q queue1,queue2 -c 2 ...
"""

import logging

from celery import shared_task
from celery.signals import task_failure, worker_ready

logger = logging.getLogger(__name__)

QUEUES = {"mqtt_client1": "queue1", "mqtt_client2": "queue2"}
RESTART_SECONDS = 5


def _run_client(task, start) -> None:
    try:
        start()
        logger.error("%s: MQTT loop ended", task.name)
    except Exception:
        logger.exception("%s: MQTT client crashed", task.name)
    logger.warning("%s: queued again, restarting in %s s", task.name, RESTART_SECONDS)
    task.apply_async(queue=QUEUES[task.name], countdown=RESTART_SECONDS)


@shared_task(bind=True, name="mqtt_client1", ignore_result=True)
def mqtt_client1(self):
    from wareApp.mqtt.client1 import start_client

    _run_client(self, start_client)


@shared_task(bind=True, name="mqtt_client2", ignore_result=True)
def mqtt_client2(self):
    from wareApp.mqtt.client2 import start_client

    _run_client(self, start_client)


def queue_clients(app) -> None:
    """Empty queue1 / queue2, then queue each MQTT client task once."""
    from kombu import Queue

    with app.connection_for_write() as conn:
        channel = conn.default_channel
        for name in QUEUES.values():
            q = Queue(name, routing_key=name)(channel)
            q.declare()
            dropped = q.purge() or 0
            if dropped:
                logger.warning("Dropped %s old message(s) from %s", dropped, name)
    for task in (mqtt_client1, mqtt_client2):
        task.apply_async(queue=QUEUES[task.name])
        logger.info("Queued %s on %s", task.name, QUEUES[task.name])


@worker_ready.connect
def _queue_on_worker_start(sender=None, **kwargs):
    queue_clients(sender.app)


@task_failure.connect
def _requeue_lost_client(sender=None, exception=None, **kwargs):
    name = getattr(sender, "name", "")
    if name in QUEUES:
        logger.error("%s lost (%r); queued again in %s s", name, exception, RESTART_SECONDS)
        sender.apply_async(queue=QUEUES[name], countdown=RESTART_SECONDS)
