from ..settings.base import *  # noqa: F401,F403

# Production defaults (override with environment variables)
DEBUG = config(
    "DEBUG",
    default=False,
    cast=bool,
)
