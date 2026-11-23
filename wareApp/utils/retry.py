"""Minimal retry decorator (replaces the optional ``tenacity`` dependency)."""

import functools
import logging
import time

logger = logging.getLogger(__name__)


def retry(attempts: int = 3, delay_seconds: float = 3.0, exceptions: tuple = (Exception,)):
    """Retry the wrapped call up to ``attempts`` times, re-raising the last error."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    if attempt == attempts:
                        raise
                    logger.warning(
                        "%s failed (attempt %s/%s): %s; retrying in %ss",
                        func.__name__,
                        attempt,
                        attempts,
                        exc,
                        delay_seconds,
                    )
                    time.sleep(delay_seconds)

        return wrapper

    return decorator
