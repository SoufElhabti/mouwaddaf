"""Scheduling: where sessions may sit inside a working day.

A session is a slot ``[start, start + session_minutes]`` that

* lies entirely inside working hours on a working day,
* does not overlap the lunch break,
* starts at least ``min_gap_minutes`` after the previous session's slot ends.

Everything here is pure: it takes the current time as an argument and never
looks at a clock itself.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .config import ScheduleConfig

_MAX_DAYS_AHEAD = 14


def _day_segments(day: datetime, cfg: ScheduleConfig) -> list[tuple[datetime, datetime]]:
    """The working stretches of ``day`` (one, or two around lunch)."""
    if day.weekday() not in cfg.workdays:
        return []
    start = datetime.combine(day.date(), cfg.work_start)
    end = datetime.combine(day.date(), cfg.work_end)
    if cfg.has_lunch:
        lunch_start = datetime.combine(day.date(), cfg.lunch_start)
        lunch_end = datetime.combine(day.date(), cfg.lunch_end)
        return [(start, lunch_start), (lunch_end, end)]
    return [(start, end)]


def session_length(cfg: ScheduleConfig) -> timedelta:
    return timedelta(minutes=cfg.session_minutes)


def min_gap(cfg: ScheduleConfig) -> timedelta:
    return timedelta(minutes=cfg.min_gap_minutes)


def next_slot(after: datetime, cfg: ScheduleConfig) -> datetime:
    """The earliest valid session start at or after ``after``."""
    length = session_length(cfg)
    after = _ceil_minute(after)
    day = after
    for _ in range(_MAX_DAYS_AHEAD + 1):
        for seg_start, seg_end in _day_segments(day, cfg):
            start = max(seg_start, after)
            if start + length <= seg_end:
                return start
        day = datetime.combine(day.date(), datetime.min.time()) + timedelta(days=1)
    raise ValueError("no valid session slot in the next two weeks; check the schedule config")


def session_budget(when: datetime, cfg: ScheduleConfig) -> timedelta | None:
    """How long a session started at ``when`` may run; ``None`` if it may not start.

    Planned slots always have the full session length ahead of them. A session
    that starts a little late (cron fired at 17:15:40 for the 17:15 slot) is
    still allowed, with its budget cut so that it ends, and reports, before
    the working stretch does. "A little" is a third of a session, at most 15
    minutes; any later and the session moves to the next free slot instead.
    """
    length = session_length(cfg)
    grace = min(length / 3, timedelta(minutes=15))
    for seg_start, seg_end in _day_segments(when, cfg):
        if seg_start <= when and seg_end - when >= length - grace:
            return min(length, seg_end - when)
    return None


def is_valid_start(when: datetime, cfg: ScheduleConfig) -> bool:
    """Can a session start right now and still finish inside working time?"""
    return session_budget(when, cfg) is not None


def in_working_hours(when: datetime, cfg: ScheduleConfig) -> bool:
    """Inside working hours on a working day, and not during lunch."""
    return any(seg_start <= when <= seg_end for seg_start, seg_end in _day_segments(when, cfg))


def in_lunch(when: datetime, cfg: ScheduleConfig) -> bool:
    if not cfg.has_lunch or when.weekday() not in cfg.workdays:
        return False
    return cfg.lunch_start <= when.time() < cfg.lunch_end


def _pack(count: int, first: datetime, gap: timedelta, cfg: ScheduleConfig) -> list[datetime]:
    """``count`` slots, each as early as possible, ``gap`` apart."""
    length = session_length(cfg)
    slots: list[datetime] = []
    cursor = first
    for _ in range(count):
        start = next_slot(cursor, cfg)
        slots.append(start)
        cursor = start + length + gap
    return slots


def plan_slots(
    count: int,
    now: datetime,
    cfg: ScheduleConfig,
    last_session_end: datetime | None = None,
) -> list[datetime]:
    """Session start times for ``count`` chunks.

    ``asap`` pacing packs them back to back with the minimum gap. ``spread``
    pacing widens the gap as far as it will go without pushing the last
    session to a later day than ``asap`` would need: the same amount of work,
    spaced across the workday like a person would.
    """
    if count <= 0:
        return []
    earliest = now
    if last_session_end is not None:
        earliest = max(earliest, last_session_end + min_gap(cfg))
    base_gap = min_gap(cfg)
    packed = _pack(count, earliest, base_gap, cfg)
    if cfg.pacing == "asap" or count == 1:
        return packed

    last_day = packed[-1].date()
    low = cfg.min_gap_minutes  # known to fit
    high = 24 * 60  # known not to fit on the same day
    while high - low > 1:
        mid = (low + high) // 2
        candidate = _pack(count, earliest, timedelta(minutes=mid), cfg)
        if candidate[-1].date() <= last_day:
            low = mid
        else:
            high = mid
    return _pack(count, earliest, timedelta(minutes=low), cfg)


def _ceil_minute(when: datetime) -> datetime:
    if when.second or when.microsecond:
        return when.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return when
