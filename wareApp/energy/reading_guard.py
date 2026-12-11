"""
Checks on cumulative meter readings before they are counted.

A meter sometimes sends a wrong value (a bad Modbus read, ``inf``, a sudden
jump), and sometimes its count really starts again from another value (meter
replaced, reset, or the simulator restarted). Legacy ``main`` keeps the old
reference after any lower reading, so in the second case the leg stays on
"smaller than previous" until someone resets the stored reading by hand.

Rules (no fixed kW limit; each meter is compared with its own recent steps):

* Not a number, ``inf``, ``nan``, negative, or ``0`` after a non-zero
  reference: invalid, ignored.
* Lower than the reference: suspect, not counted. The ERROR message is still
  published, as legacy does.
* A rise more than ``SPIKE_RATIO`` times the meter's biggest recent step (per
  second, over its last ``SAMPLES`` counted readings, at least a
  ``MIN_WINDOW_SECONDS`` window) is HELD: not counted, not published.
  - The next reading back between the reference and the held value: the held
    reading was a spike. It is dropped and the new reading is counted from
    the reference (500, 600, 503 counts 3).
  - Further big steps keep holding.
  - Readings that keep rising with normal steps confirm it:
      the jump is about the size of the steps (load really rose): everything
      from the reference is counted (SURGE), after one confirming reading;
      the jump is much larger than the steps (``STEP_RATIO``): the meter's
      count moved, the first held reading becomes the reference and
      consumption from it is counted (REBASE), after
      ``ENERGY_REBASE_READINGS`` readings.
  - ``SLOW_READINGS`` rising readings in a row are accepted whatever the
    steps, so a leg can never stay stuck.
* Lower readings that keep rising steadily also re-base (REBASE).
* A meter needs ``MIN_SAMPLES`` counted readings before spikes are held (after
  a gateway restart too); until then every rise is counted, as in legacy.
  A meter whose recent steps were all 0 holds any rise for one reading.

The state lives in memory: a restart only restarts the learning.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings

COUNT = "count"
LOWER = "lower"
JUMP = "jump"
REBASE = "rebase"
SURGE = "surge"
INVALID = "invalid"

SPIKE_RATIO = 10
STEP_RATIO = 10
SAMPLES = 12
MIN_SAMPLES = 3
MIN_WINDOW_SECONDS = 60
SLOW_READINGS = 10


@dataclass
class _Series:
    first_value: float
    first_time: datetime
    last_value: float
    last_time: datetime
    readings: int = 1
    max_step: float = 0.0
    steady: bool = True


@dataclass
class Decision:
    action: str
    reference_value: float
    reference_time: datetime | None
    readings: int = 0
    discarded: float | None = None


_series: dict[str, _Series] = {}
_rates: dict[str, deque] = {}
_lock = threading.Lock()


def rebase_readings() -> int:
    return max(2, int(getattr(settings, "ENERGY_REBASE_READINGS", 3)))


def parse_reading(message: str) -> float | None:
    """Return the reading as a float, or None when it cannot be a meter count."""
    try:
        value = float(message)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _window(seconds: float | None) -> float:
    return max(seconds or 0.0, MIN_WINDOW_SECONDS)


def _top_rate(meter: str) -> float | None:
    """Biggest recent step of this meter (Wh per second), None while learning."""
    rates = _rates.get(meter)
    if not rates or len(rates) < MIN_SAMPLES:
        return None
    return max(rates)


def _learn(meter: str, delta_wh: float, seconds: float | None) -> None:
    if seconds is not None and delta_wh >= 0:
        _rates.setdefault(meter, deque(maxlen=SAMPLES)).append(delta_wh / _window(seconds))


def _big(meter: str, delta_wh: float, seconds: float | None) -> bool:
    if delta_wh <= 0:
        return False
    top = _top_rate(meter)
    if top is None:
        return False
    # Readings queued during an outage arrive seconds apart but each covers a
    # full interval: the window is at least MIN_WINDOW_SECONDS, for learning too.
    return delta_wh > SPIKE_RATIO * top * _window(seconds)


def check(
    meter: str,
    value: float,
    reference: float,
    reference_time: datetime | None,
    now: datetime,
) -> Decision:
    """Decide what to do with ``value`` given the stored reference."""
    if value == 0 and reference > 0:
        return Decision(INVALID, reference, reference_time)
    elapsed = (now - reference_time).total_seconds() if reference_time else None
    with _lock:
        s = _series.get(meter)
        if value >= reference and not _big(meter, value - reference, elapsed):
            _series.pop(meter, None)
            _learn(meter, value - reference, elapsed)
            dropped = s.last_value if s is not None and s.last_value > value >= reference else None
            return Decision(COUNT, reference, reference_time, discarded=dropped)

        jump = s.first_value - reference if s is not None else 0.0
        if s is not None and value >= s.last_value:
            step = value - s.last_value
            seconds = (now - s.last_time).total_seconds()
            normal = not _big(meter, step, seconds)
            if not normal and _top_rate(meter) == 0 and jump > 0 and jump <= STEP_RATIO * step:
                normal = True  # idle meter switched on: steps like the first rise
            s.steady = s.steady and normal
            s.max_step = max(s.max_step, step)
            s.last_value, s.last_time = value, now
            s.readings += 1
        else:
            s = _series[meter] = _Series(value, now, value, now)
            jump = s.first_value - reference

        surge = jump > 0 and jump <= STEP_RATIO * s.max_step
        confirmed = s.last_value > s.first_value and (
            (s.steady and (surge or s.readings >= rebase_readings()))
            or s.readings >= max(SLOW_READINGS, rebase_readings())
        )
        if confirmed:
            del _series[meter]
            if surge:
                _learn(meter, s.max_step, (now - s.first_time).total_seconds() / max(s.readings - 1, 1))
                return Decision(SURGE, reference, reference_time, s.readings)
            _rates.pop(meter, None)
            return Decision(REBASE, s.first_value, s.first_time, s.readings)
        return Decision(LOWER if value < reference else JUMP, reference, reference_time, s.readings)


def reset() -> None:
    """Forget all state (tests)."""
    with _lock:
        _series.clear()
        _rates.clear()
