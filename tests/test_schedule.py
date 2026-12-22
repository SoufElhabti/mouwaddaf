"""Scheduling: working hours, gaps between sessions, the lunch break."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest

from mouwaddaf.config import ScheduleConfig
from mouwaddaf.schedule import (
    in_lunch,
    in_working_hours,
    is_valid_start,
    next_slot,
    plan_slots,
    session_budget,
)

# 09:00-18:00, lunch 12:30-13:30, 45-minute sessions, 30-minute gap, Mon-Fri
CFG = ScheduleConfig()
ASAP = ScheduleConfig(pacing="asap")
NO_LUNCH = ScheduleConfig(lunch_start=None, lunch_end=None, pacing="asap")

MON = datetime(2026, 1, 5)
FRI = datetime(2026, 1, 9)


def at(day: datetime, hhmm: str) -> datetime:
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return day.replace(hour=hours, minute=minutes)


def assert_all_valid(slots: list[datetime], cfg: ScheduleConfig) -> None:
    session = timedelta(minutes=cfg.session_minutes)
    gap = timedelta(minutes=cfg.min_gap_minutes)
    for slot in slots:
        end = slot + session
        assert slot.weekday() in cfg.workdays, f"{slot} is not a working day"
        assert cfg.work_start <= slot.time() and end.time() <= cfg.work_end, f"{slot} outside hours"
        assert end.date() == slot.date()
        if cfg.has_lunch:
            lunch_start = datetime.combine(slot.date(), cfg.lunch_start)
            lunch_end = datetime.combine(slot.date(), cfg.lunch_end)
            assert end <= lunch_start or slot >= lunch_end, f"{slot} overlaps lunch"
    for previous, following in zip(slots, slots[1:]):
        assert following >= previous + session + gap, f"gap too short before {following}"


# ---- next_slot: working hours


def test_before_work_waits_for_the_start_of_the_day():
    assert next_slot(at(MON, "06:15"), CFG) == at(MON, "09:00")


def test_during_work_starts_right_away():
    assert next_slot(at(MON, "10:07"), CFG) == at(MON, "10:07")


def test_seconds_are_rounded_up_to_the_next_minute():
    assert next_slot(at(MON, "10:07").replace(second=1), CFG) == at(MON, "10:08")


def test_a_session_must_end_before_the_day_does():
    assert next_slot(at(MON, "17:15"), CFG) == at(MON, "17:15")  # ends 18:00 sharp
    assert next_slot(at(MON, "17:16"), CFG) == at(MON + timedelta(days=1), "09:00")


def test_after_work_moves_to_the_next_morning():
    assert next_slot(at(MON, "21:30"), CFG) == at(MON + timedelta(days=1), "09:00")


def test_weekend_is_skipped():
    saturday = FRI + timedelta(days=1)
    assert next_slot(at(FRI, "17:30"), CFG) == at(FRI + timedelta(days=3), "09:00")
    assert next_slot(at(saturday, "10:00"), CFG) == at(FRI + timedelta(days=3), "09:00")


def test_custom_workdays():
    sunday_to_thursday = ScheduleConfig(workdays=(6, 0, 1, 2, 3))
    saturday = FRI + timedelta(days=1)
    assert next_slot(at(FRI, "10:00"), sunday_to_thursday) == at(saturday + timedelta(days=1), "09:00")


# ---- next_slot: lunch


def test_a_session_may_end_exactly_when_lunch_starts():
    assert next_slot(at(MON, "11:45"), CFG) == at(MON, "11:45")


def test_a_session_that_would_run_into_lunch_waits_until_after():
    assert next_slot(at(MON, "11:46"), CFG) == at(MON, "13:30")


def test_no_session_starts_during_lunch():
    assert next_slot(at(MON, "12:45"), CFG) == at(MON, "13:30")


def test_without_a_lunch_break_midday_is_fine():
    assert next_slot(at(MON, "12:10"), NO_LUNCH) == at(MON, "12:10")


# ---- status helpers


def test_in_lunch_and_in_working_hours():
    assert in_lunch(at(MON, "12:30"), CFG) and in_lunch(at(MON, "13:29"), CFG)
    assert not in_lunch(at(MON, "13:30"), CFG)
    assert not in_lunch(at(FRI + timedelta(days=1), "12:45"), CFG)  # Saturday
    assert in_working_hours(at(MON, "09:00"), CFG) and in_working_hours(at(MON, "16:00"), CFG)
    assert not in_working_hours(at(MON, "12:45"), CFG)
    assert not in_working_hours(at(MON, "08:59"), CFG)
    assert not in_working_hours(at(FRI + timedelta(days=1), "10:00"), CFG)


# ---- late starts


def test_a_planned_slot_gets_the_full_session():
    assert session_budget(at(MON, "09:00"), CFG) == timedelta(minutes=45)
    assert is_valid_start(at(MON, "17:15"), CFG)


def test_a_slightly_late_start_is_allowed_but_ends_on_time():
    late = at(MON, "17:15").replace(second=40)
    budget = session_budget(late, CFG)
    assert budget == timedelta(minutes=44, seconds=20)
    assert late + budget == at(MON, "18:00")
    before_lunch = at(MON, "11:55")
    assert before_lunch + session_budget(before_lunch, CFG) == at(MON, "12:30")


@pytest.mark.parametrize("hhmm", ["08:59", "12:10", "12:45", "17:35", "18:00", "23:00"])
def test_too_late_or_outside_hours_cannot_start(hhmm):
    assert session_budget(at(MON, hhmm), CFG) is None
    assert not is_valid_start(at(MON, hhmm), CFG)


def test_weekend_cannot_start():
    assert not is_valid_start(at(FRI + timedelta(days=1), "10:00"), CFG)


# ---- plan_slots: gaps


def test_asap_packs_sessions_with_exactly_the_minimum_gap():
    slots = plan_slots(3, at(MON, "08:00"), ASAP)
    assert slots == [at(MON, "09:00"), at(MON, "10:15"), at(MON, "11:30")]
    assert_all_valid(slots, ASAP)


def test_asap_jumps_over_lunch_and_over_the_night():
    slots = plan_slots(8, at(MON, "08:00"), ASAP)
    assert slots == [
        at(MON, "09:00"),
        at(MON, "10:15"),
        at(MON, "11:30"),
        at(MON, "13:30"),
        at(MON, "14:45"),
        at(MON, "16:00"),
        at(MON, "17:15"),
        at(MON + timedelta(days=1), "09:00"),
    ]
    assert_all_valid(slots, ASAP)


def test_spread_uses_the_whole_workday():
    slots = plan_slots(3, at(MON, "08:50"), CFG)
    assert slots == [at(MON, "09:00"), at(MON, "13:30"), at(MON, "17:15")]
    assert_all_valid(slots, CFG)


def test_spread_never_takes_more_days_than_asap():
    for count in range(1, 9):
        for start in ("08:00", "10:40", "12:45", "15:30", "17:50"):
            now = at(MON, start)
            spread = plan_slots(count, now, CFG)
            asap = plan_slots(count, now, ASAP)
            assert len(spread) == count
            assert_all_valid(spread, CFG)
            assert spread[0] == asap[0], "the first session is never delayed"
            assert spread[-1].date() == asap[-1].date()
            assert spread[-1] >= asap[-1]


def test_gap_after_the_previous_session_is_respected():
    last_end = at(MON, "10:20")
    slots = plan_slots(2, at(MON, "10:25"), ASAP, last_session_end=last_end)
    assert slots[0] == at(MON, "10:50")  # 10:20 + 30 minutes, not 10:25
    assert_all_valid(slots, ASAP)


def test_zero_gap_and_custom_lengths():
    cfg = ScheduleConfig(session_minutes=60, min_gap_minutes=0, pacing="asap")
    slots = plan_slots(4, at(MON, "09:00"), cfg)
    assert slots == [at(MON, "09:00"), at(MON, "10:00"), at(MON, "11:00"), at(MON, "13:30")]
    assert_all_valid(slots, cfg)


def test_short_day_with_long_sessions():
    cfg = ScheduleConfig(
        work_start=time(10, 0),
        work_end=time(16, 0),
        lunch_start=time(12, 0),
        lunch_end=time(14, 0),
        session_minutes=120,
        min_gap_minutes=15,
    )
    slots = plan_slots(3, at(MON, "07:00"), cfg)
    assert slots == [at(MON, "10:00"), at(MON, "14:00"), at(MON + timedelta(days=1), "10:00")]
    assert_all_valid(slots, cfg)


def test_nothing_to_schedule():
    assert plan_slots(0, at(MON, "09:00"), CFG) == []


def test_friday_afternoon_spills_into_monday():
    slots = plan_slots(3, at(FRI, "16:30"), ASAP)
    assert slots == [
        at(FRI, "16:30"),
        at(FRI + timedelta(days=3), "09:00"),
        at(FRI + timedelta(days=3), "10:15"),
    ]
    assert_all_valid(slots, ASAP)
