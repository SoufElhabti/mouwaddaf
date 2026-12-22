"""Plan validation: what the planner may send back, and what plan.json may hold."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from mouwaddaf.errors import PlanError
from mouwaddaf.plan import (
    Plan,
    load_plan,
    new_plan,
    parse_agent_plan,
    save_plan,
    slugify,
)


def chunks(count: int) -> list[dict]:
    return [{"title": f"Step {n}", "description": f"Do step {n}."} for n in range(1, count + 1)]


def reply(count: int = 3, **extra) -> str:
    return json.dumps({"chunks": chunks(count), **extra})


@pytest.mark.parametrize("count", [3, 5, 8])
def test_accepts_three_to_eight_chunks(count):
    parsed = parse_agent_plan(reply(count))
    assert len(parsed) == count
    assert parsed[0] == {"title": "Step 1", "description": "Do step 1."}


@pytest.mark.parametrize("count", [0, 1, 2, 9, 20])
def test_rejects_too_few_or_too_many_chunks(count):
    with pytest.raises(PlanError, match="between 3 and 8"):
        parse_agent_plan(reply(count))


def test_accepts_a_single_code_fence_around_the_json():
    fenced = "```json\n" + reply(4) + "\n```"
    assert len(parse_agent_plan(fenced)) == 4


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "Here is the plan:\n" + reply(3),
        reply(3) + "\nHope this helps!",
        "```json\n" + reply(3) + "\n```\nAnything else?",
        "{not json}",
        "[1, 2, 3]",
        '"just a string"',
    ],
)
def test_rejects_anything_that_is_not_exactly_one_json_object(text):
    with pytest.raises(PlanError):
        parse_agent_plan(text)


def test_rejects_extra_top_level_keys():
    with pytest.raises(PlanError, match="unexpected top-level"):
        parse_agent_plan(reply(3, notes="extra"))


def test_rejects_missing_chunks_key():
    with pytest.raises(PlanError, match='"chunks"'):
        parse_agent_plan(json.dumps({"steps": chunks(3)}))


def test_rejects_chunks_that_are_not_a_list():
    with pytest.raises(PlanError, match="array"):
        parse_agent_plan(json.dumps({"chunks": {"1": "a"}}))


@pytest.mark.parametrize(
    "bad_chunk, message",
    [
        ("a string", "must be a JSON object"),
        ({"title": "Only a title"}, "missing description"),
        ({"title": "T", "description": "D", "estimate": "1h"}, "unexpected estimate"),
        ({"title": "", "description": "D"}, "title must be a non-empty string"),
        ({"title": "   ", "description": "D"}, "title must be a non-empty string"),
        ({"title": 7, "description": "D"}, "title must be a non-empty string"),
        ({"title": "T", "description": ""}, "description must be a non-empty string"),
        ({"title": "T", "description": None}, "description must be a non-empty string"),
        ({"title": "x" * 121, "description": "D"}, "title is longer"),
        ({"title": "T", "description": "x" * 2001}, "description is longer"),
    ],
)
def test_rejects_malformed_chunks(bad_chunk, message):
    data = {"chunks": chunks(2) + [bad_chunk]}
    with pytest.raises(PlanError, match=message) as excinfo:
        parse_agent_plan(json.dumps(data))
    assert "chunk 3" in str(excinfo.value)  # the error says which chunk is wrong


def test_rejects_duplicate_titles_ignoring_case():
    data = {"chunks": chunks(3) + [{"title": "STEP 1", "description": "again"}]}
    with pytest.raises(PlanError, match="duplicate title"):
        parse_agent_plan(json.dumps(data))


def test_rejects_duplicate_json_keys():
    text = '{"chunks": [], "chunks": ' + json.dumps(chunks(3)) + "}"
    with pytest.raises(PlanError, match="duplicate key"):
        parse_agent_plan(text)


def test_rejects_non_standard_json_constants():
    with pytest.raises(PlanError):
        parse_agent_plan('{"chunks": NaN}')


def test_normalises_whitespace_in_titles():
    data = {"chunks": [{"title": "  Step\n one ", "description": " d "}] + chunks(3)[1:]}
    parsed = parse_agent_plan(json.dumps(data))
    assert parsed[0] == {"title": "Step one", "description": "d"}


# ---- slugs


@pytest.mark.parametrize(
    "task, slug",
    [
        ("Add a /health endpoint", "add-a-health-endpoint"),
        ("  Fix:   the LOGIN bug!!  ", "fix-the-login-bug"),
        ("Réécrire l'export CSV", "reecrire-l-export-csv"),
    ],
)
def test_slugify(task, slug):
    assert slugify(task) == slug


def test_slugify_is_short_and_never_empty():
    long = slugify("word " * 40)
    assert 0 < len(long) <= 40 and not long.endswith("-")
    arabic = slugify("إضافة صفحة جديدة")
    assert arabic.startswith("task-") and len(arabic) == len("task-") + 8
    assert slugify("إضافة صفحة جديدة") == arabic  # deterministic


# ---- plan.json


def make_plan() -> Plan:
    slots = [datetime(2026, 1, 5, 9), datetime(2026, 1, 5, 13, 30), datetime(2026, 1, 5, 17, 15)]
    return new_plan(
        "Add login",
        "add-login",
        "mouwaddaf/add-login",
        "main",
        "a" * 40,
        datetime(2026, 1, 5, 8, 50),
        chunks(3),
        slots,
    )


def test_plan_round_trips_through_disk(tmp_path):
    plan = make_plan()
    plan.chunks[0].status = "done"
    plan.chunks[0].commit = "b" * 40
    path = tmp_path / "plan.json"
    save_plan(path, plan)
    loaded = load_plan(path)
    assert loaded.to_dict() == plan.to_dict()
    assert loaded.done_count == 1 and not loaded.complete
    assert loaded.next_chunk.id == 2
    assert not (tmp_path / "plan.json.tmp").exists()  # written atomically


def test_empty_plan_file_means_no_task(tmp_path):
    path = tmp_path / "plan.json"
    assert load_plan(path) is None
    path.write_text("{}\n")
    assert load_plan(path) is None


def test_plan_json_must_be_valid(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text("{oops")
    with pytest.raises(PlanError, match="not valid JSON"):
        load_plan(path)


def test_stored_plan_cannot_point_at_a_non_mouwaddaf_branch():
    data = make_plan().to_dict()
    data["branch"] = "main"
    with pytest.raises(PlanError, match="must start with 'mouwaddaf/'"):
        Plan.from_dict(data)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.pop("task"), "missing key 'task'"),
        (lambda d: d.update(version=99), "unsupported version"),
        (lambda d: d.update(chunks=[]), "non-empty list"),
        (lambda d: d["chunks"][1].update(status="started"), "unknown status"),
        (lambda d: d["chunks"][1].update(id=7), "must have id 2"),
        (lambda d: d["chunks"][0].update(scheduled_at="tomorrow"), "not an ISO datetime"),
    ],
)
def test_stored_plan_is_validated(mutate, message):
    data = make_plan().to_dict()
    mutate(data)
    with pytest.raises(PlanError, match=message):
        Plan.from_dict(data)


def test_new_plan_needs_one_slot_per_chunk():
    with pytest.raises(PlanError):
        new_plan("t", "t", "mouwaddaf/t", "main", "a" * 40, datetime(2026, 1, 5), chunks(3), [])
