"""The injectable clock."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import pytest

import mouwaddaf
from mouwaddaf.clock import FakeClock, ScaledClock, SystemClock
from mouwaddaf.config import parse_config
from mouwaddaf.engine import resolve_clock

MONDAY = datetime(2026, 1, 5, 8, 50)


def test_fake_clock_sleep_moves_workday_time_only_by_what_was_asked():
    clock = FakeClock(MONDAY)
    clock.sleep(600)
    assert clock.now() == MONDAY + timedelta(minutes=10)
    assert clock.monotonic() == 600
    assert clock.sleeps == [600]


def test_fake_clock_real_sleep_respects_the_time_scale():
    clock = FakeClock(MONDAY, time_scale=60)
    clock.real_sleep(2)  # two real seconds of agent work
    assert clock.monotonic() == 2
    assert clock.now() == MONDAY + timedelta(minutes=2)
    clock.sleep(3600)  # an hour of workday waiting costs one real minute
    assert clock.monotonic() == 62


def test_scaled_clock_runs_faster_than_real_time():
    clock = ScaledClock(3600, time.time(), MONDAY)  # one real second = one workday hour
    time.sleep(0.05)
    elapsed = (clock.now() - MONDAY).total_seconds()
    assert 100 <= elapsed <= 3600


def test_scaled_clock_sleep_is_scaled_down():
    clock = ScaledClock(10_000, time.time(), MONDAY)
    started = time.monotonic()
    clock.sleep(600)  # ten workday minutes -> 60 ms
    assert time.monotonic() - started < 0.5


def test_scaled_clock_rejects_a_non_positive_scale():
    with pytest.raises(ValueError):
        ScaledClock(0, time.time(), MONDAY)


def test_real_time_config_uses_the_system_clock(tmp_path):
    clock = resolve_clock(parse_config(""), tmp_path / "state.json")
    assert isinstance(clock, SystemClock)
    assert not (tmp_path / "state.json").exists()
    assert abs((clock.now() - datetime.now()).total_seconds()) < 2


def test_simulated_clock_is_anchored_once_and_shared_between_processes(tmp_path):
    cfg = parse_config('[time]\ntime_scale = 600\nsim_start = "2026-01-05T08:50"\n')
    state = tmp_path / "state.json"
    first = resolve_clock(cfg, state)
    assert isinstance(first, ScaledClock) and first.time_scale == 600
    assert first.now() - MONDAY < timedelta(minutes=30)
    anchor = json.loads(state.read_text())["clock"]
    assert anchor["sim_anchor"] == "2026-01-05T08:50:00"

    time.sleep(0.05)
    second = resolve_clock(cfg, state)  # what another `mouwaddaf` process would do
    assert json.loads(state.read_text())["clock"] == anchor, "the anchor must not move"
    assert abs((second.now() - first.now()).total_seconds()) <= 1
    assert second.now() > MONDAY


def test_changing_the_scale_keeps_simulated_time_continuous(tmp_path):
    state = tmp_path / "state.json"
    fast = resolve_clock(parse_config("[time]\ntime_scale = 36000\n"), state)
    time.sleep(0.1)  # one simulated hour
    before = fast.now()
    slow = resolve_clock(parse_config("[time]\ntime_scale = 2\n"), state)
    assert timedelta(0) <= slow.now() - before < timedelta(minutes=30)


def test_only_the_clock_module_reads_the_time():
    """All time goes through one injectable clock: nothing else may ask the OS."""
    import re
    from pathlib import Path

    package = Path(mouwaddaf.__file__).parent
    forbidden = re.compile(
        r"datetime\.now\(|datetime\.utcnow\(|datetime\.today\(|date\.today\(|"
        r"\btime\.sleep\(|\btime\.time\(|\btime\.monotonic\("
    )
    offenders = []
    for path in package.rglob("*.py"):
        if path.name == "clock.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if forbidden.search(line):
                offenders.append(f"{path.relative_to(package)}:{number}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
