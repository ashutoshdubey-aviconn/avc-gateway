"""Test settings (lightweight) for unit tests."""

import os

from ..settings.base import *  # noqa: F401,F403

# Use in-memory SQLite for fast tests
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

# Predictable secret for tests
SECRET_KEY = os.environ.get("SECRET_KEY", "test-secret-key")
DEBUG = True

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# HTTP recovery settings for tests (keep local and deterministic)
HTTP_RECOVERY_SERVER_API_URL = "http://testserver/api/v1/recovery/upload/"
HTTP_RECOVERY_ODROID_API_URL = "http://testserver/api/sync/recovery/data/"
HTTP_RECOVERY_MQTT_HOST = "127.0.0.1"
HTTP_RECOVERY_MQTT_PORT = 5003
HTTP_RECOVERY_SYNC_TOPIC = "/test/sync/topic"
HTTP_RECOVERY_RECOVERY_TOPIC = "/test/recovery/topic"

# Do not pace recovery publishes in tests
RECOVERY_HOURLY_PUBLISH_DELAY_SECONDS = 0
