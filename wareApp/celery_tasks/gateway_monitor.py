import logging
import os
from datetime import timedelta

import requests
from celery import shared_task
from django.conf import settings
from django.utils import timezone

# tenacity is optional at import time; provide no-op fallbacks if unavailable
try:
    from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_fixed
except Exception:  # pragma: no cover - fallback for environments without tenacity

    def retry(*a, **k):
        def _dec(f):
            return f

        return _dec

    def retry_if_exception_type(*a, **k):
        return None

    def stop_after_attempt(*a, **k):
        return None

    def wait_fixed(*a, **k):
        return None


logger = logging.getLogger("wareApp.gateway")


class ReadGatewayStatus:
    """Read host-specific temperature and CPU frequency values.

    These methods read sysfs files and return floats or None if not present.
    """

    def read_cpu_frequency(self, cpu_core):
        path = f"/sys/devices/system/cpu/cpu{cpu_core}/cpufreq/scaling_cur_freq"
        try:
            with open(path, "r") as f:
                return int(f.read().strip()) / 1_000_000
        except Exception:
            return None

    def read_temperature(self):
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                return int(f.read().strip()) / 1000
        except Exception:
            return None

    def read_all_cpu_frequency(self):
        cpu_status = {}
        total_cpu = os.cpu_count() or 0
        for cpu in range(total_cpu):
            cpu_status[f"CPU_{cpu}"] = self.read_cpu_frequency(cpu)
        return cpu_status

    def read_fan_pwm(self):
        pwm_file = "/sys/devices/platform/pwm-fan/hwmon/hwmon0/pwm1"
        if not os.path.exists(pwm_file):
            return None
        try:
            with open(pwm_file) as f:
                return int(f.read().strip())
        except Exception:
            return None


class ResponseAPI:
    """Encapsulate server calls with retries and timeouts."""

    SERVER_URL = getattr(
        settings,
        "GATEWAY_ALERT_SERVER_URL",
        "http://127.0.0.1:8000/temps_api/api/dispatch/mail/",
    )

    def __init__(self):
        self.session = requests.Session()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_fixed(3),
        retry=retry_if_exception_type((requests.exceptions.RequestException, requests.exceptions.HTTPError)),
        reraise=True,
    )
    def trigger_server_email_service(self, payload):
        resp = self.session.post(url=self.SERVER_URL, json=payload, timeout=10)
        resp.raise_for_status()
        return resp


@shared_task(bind=True, ignore_result=True)
def check_gateway_temperature(self):
    """Single-run temperature check.

    Intended to be scheduled by Celery Beat. This task does not loop.
    """
    gateway = ReadGatewayStatus()
    response_api = ResponseAPI()

    temp_threshold = getattr(settings, "GATEWAY_TEMPERATURE_THRESHOLD", 85)
    min_interval_minutes = getattr(settings, "GATEWAY_ALERT_MIN_INTERVAL_MINUTES", 30)

    try:
        temperature = gateway.read_temperature()
        cpu_status = gateway.read_all_cpu_frequency()
        fan_pwm = gateway.read_fan_pwm()

        logger.info(
            "Gateway temperature check: temp=%s cpu=%s pwm=%s",
            temperature,
            cpu_status,
            fan_pwm,
        )

        if temperature is None:
            logger.debug("No temperature sensor available; skipping alert logic")
            return

        if temperature >= temp_threshold:
            payload = {
                "Temperature": round(temperature, 2),
                "CPU Status": cpu_status,
                "Fan PWM": fan_pwm,
            }

            # Decide whether to trigger based on last trigger time in DB (if present)
            try:
                from wareApp.models import TemperatureSystem

                latest_entry = TemperatureSystem.objects.order_by("-api_trigger_time").first()
            except Exception:
                # model not available in this environment (tests or minimal setups)
                TemperatureSystem = None
                latest_entry = None

            should_trigger = False
            if latest_entry is None:
                should_trigger = True
            else:
                last_time = getattr(latest_entry, "api_trigger_time", None)
                if last_time is None:
                    should_trigger = True
                else:
                    if timezone.now() - last_time >= timedelta(minutes=min_interval_minutes):
                        should_trigger = True

            if should_trigger:
                resp = response_api.trigger_server_email_service(payload)
                # Try to persist event if model available
                try:
                    if resp is not None and TemperatureSystem is not None:
                        TemperatureSystem.objects.create(
                            fan_pwm=fan_pwm,
                            temperature=temperature,
                            cpu_frequencies=cpu_status,
                            api_trigger_response=getattr(resp, "status_code", None),
                            api_trigger_time=timezone.now(),
                        )
                except Exception:
                    logger.exception("Failed to persist TemperatureSystem entry")

    except Exception:
        logger.exception("check_gateway_temperature failed")
