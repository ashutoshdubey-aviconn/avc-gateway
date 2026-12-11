"""Phase 1 Celery tasks: MQTT clients on queue1 / queue2 (wareApp/tasks.py)."""

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from wareApp import tasks
from warehouse.celery import app


class RunClientTests(SimpleTestCase):
    def test_crashed_client_queues_itself_again(self):
        def boom():
            raise ConnectionError("broker gone")

        with patch.object(tasks.mqtt_client1, "apply_async") as again:
            tasks._run_client(tasks.mqtt_client1, boom)
        again.assert_called_once_with(queue="queue1", countdown=tasks.RESTART_SECONDS)

    def test_ended_loop_queues_itself_again(self):
        with patch.object(tasks.mqtt_client2, "apply_async") as again:
            tasks._run_client(tasks.mqtt_client2, lambda: None)
        again.assert_called_once_with(queue="queue2", countdown=tasks.RESTART_SECONDS)

    def test_routes(self):
        from django.conf import settings

        self.assertEqual(settings.CELERY_TASK_ROUTES["mqtt_client1"], {"queue": "queue1"})
        self.assertEqual(settings.CELERY_TASK_ROUTES["mqtt_client2"], {"queue": "queue2"})
        self.assertEqual(settings.CELERY_WORKER_PREFETCH_MULTIPLIER, 1)
        self.assertFalse(settings.CELERY_TASK_ACKS_LATE)


@override_settings(CELERY_TASK_ALWAYS_EAGER=False)
class QueueClientsTests(SimpleTestCase):
    """Uses the in-memory broker: real queues, purge and publish."""

    def setUp(self):
        self._old = (app.conf.broker_url, app.conf.task_always_eager)
        app.conf.broker_url = "memory://"
        app.conf.task_always_eager = False

    def tearDown(self):
        app.conf.broker_url, app.conf.task_always_eager = self._old

    def _messages(self, name):
        from kombu import Queue

        with app.connection_for_write() as conn:
            q = Queue(name, routing_key=name)(conn.default_channel)
            q.declare()
            out = []
            while True:
                m = q.get(no_ack=True)
                if m is None:
                    return out
                out.append(m.headers["task"])

    def test_each_client_queued_once_and_old_copies_dropped(self):
        # Two old copies left over from before a restart (the legacy failure).
        for _ in range(2):
            tasks.mqtt_client1.apply_async(queue="queue1")
        tasks.queue_clients(app)
        self.assertEqual(self._messages("queue1"), ["mqtt_client1"])
        self.assertEqual(self._messages("queue2"), ["mqtt_client2"])


class LostClientTests(SimpleTestCase):
    def test_lost_client_is_queued_again(self):
        with patch.object(tasks.mqtt_client2, "apply_async") as again:
            tasks._requeue_lost_client(sender=tasks.mqtt_client2, exception=RuntimeError("Worker exited prematurely"))
        again.assert_called_once_with(queue="queue2", countdown=tasks.RESTART_SECONDS)

    def test_other_tasks_ignored(self):
        other = type("T", (), {"name": "debug_task", "apply_async": lambda *a, **k: 1 / 0})()
        tasks._requeue_lost_client(sender=other, exception=RuntimeError("x"))
