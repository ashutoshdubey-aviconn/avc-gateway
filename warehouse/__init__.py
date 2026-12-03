"""
Module warehouse.__init__

Celery is optional. Gateways run the MQTT clients as systemd services
(``manage.py run_mqtt``) and do not install Celery.
"""

try:
    from .celery import app as celery_app
except ImportError:  # Celery not installed (gateway runtime)
    celery_app = None

__all__ = ("celery_app",)
