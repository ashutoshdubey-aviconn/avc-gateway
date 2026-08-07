from ..settings.base import *  # noqa: F401,F403

# Development convenience overrides
DEBUG = True

# Schedule the gateway monitor task during development via Celery Beat
CELERY_BEAT_SCHEDULE = {
    "gateway-temperature-check": {
        "task": "wareApp.celery_tasks.gateway_monitor.check_gateway_temperature",
        "schedule": 30.0,  # seconds
    },
}
