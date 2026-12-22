"""The one clock everything goes through.

There are two kinds of time in mouwaddaf:

* *workday time* (``now`` / ``sleep``): the wall clock the schedule lives on.
  With ``time_scale = 1`` it is the real local time. With a larger scale it is
  a simulated clock that runs faster, so a whole workday fits in a demo.
* *real time* (``monotonic`` / ``real_sleep``): actual elapsed seconds, used
  to measure how long the agent truly worked.

Nothing else in the code base calls ``datetime.now`` or ``time.sleep``.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta


def real_epoch() -> float:
    """Real seconds since the epoch: only used to anchor a simulated clock."""
    return time.time()


class Clock:
    """Interface. ``now`` returns a naive local datetime."""

    time_scale: float = 1.0

    def now(self) -> datetime:
        raise NotImplementedError

    def sleep(self, seconds: float) -> None:
        """Sleep for ``seconds`` of workday time."""
        raise NotImplementedError

    def monotonic(self) -> float:
        """Real seconds from an arbitrary origin."""
        raise NotImplementedError

    def real_sleep(self, seconds: float) -> None:
        """Sleep for ``seconds`` of real time."""
        raise NotImplementedError


class SystemClock(Clock):
    """Real local time."""

    time_scale = 1.0

    def now(self) -> datetime:
        return datetime.now().replace(microsecond=0)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def monotonic(self) -> float:
        return time.monotonic()

    def real_sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class ScaledClock(Clock):
    """A simulated workday clock running ``time_scale`` times faster.

    ``sim_anchor`` is the workday time that corresponds to the real epoch
    second ``real_anchor``. Both are persisted in ``.mouwaddaf/state.json`` so
    that separate ``mouwaddaf tick`` processes agree on what time it is.
    """

    MIN_REAL_SLEEP = 0.01

    def __init__(self, time_scale: float, real_anchor: float, sim_anchor: datetime):
        if time_scale <= 0:
            raise ValueError("time_scale must be positive")
        self.time_scale = float(time_scale)
        self.real_anchor = float(real_anchor)
        self.sim_anchor = sim_anchor

    def now(self) -> datetime:
        elapsed = (real_epoch() - self.real_anchor) * self.time_scale
        return (self.sim_anchor + timedelta(seconds=elapsed)).replace(microsecond=0)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(max(seconds / self.time_scale, self.MIN_REAL_SLEEP))

    def monotonic(self) -> float:
        return time.monotonic()

    def real_sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class FakeClock(Clock):
    """A fully deterministic clock for tests: sleeping just moves the hands."""

    def __init__(self, start: datetime, time_scale: float = 1.0):
        self._now = start
        self._real = 0.0
        self.time_scale = float(time_scale)
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self._now.replace(microsecond=0)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.sleeps.append(seconds)
            self._now += timedelta(seconds=seconds)
            self._real += seconds / self.time_scale

    def monotonic(self) -> float:
        return self._real

    def real_sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._real += seconds
            self._now += timedelta(seconds=seconds * self.time_scale)

    def set(self, when: datetime) -> None:
        self._now = when
