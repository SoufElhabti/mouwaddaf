"""The journal: an append-only JSONL file."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from mouwaddaf.journal import Journal, JournalError

T0 = datetime(2026, 1, 5, 9, 0)


def test_missing_file_reads_as_empty(tmp_path):
    assert Journal(tmp_path / "journal.jsonl").read() == []


def test_append_writes_one_json_object_per_line(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    first = journal.append("plan", T0, "task-a", task="Do A")
    second = journal.append("session", T0.replace(hour=10), "task-a", session=1, status="done")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert [json.loads(line) for line in lines] == [first, second]
    assert first == {"seq": 1, "at": "2026-01-05T09:00:00", "kind": "plan", "slug": "task-a", "task": "Do A"}
    assert second["seq"] == 2 and second["status"] == "done"


def test_appending_never_changes_what_is_already_there(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    snapshots = []
    for number in range(1, 6):
        journal.append("session", T0, "t", session=number, summary=f"did {number}")
        snapshots.append(path.read_bytes())
    for earlier, later in zip(snapshots, snapshots[1:]):
        assert later.startswith(earlier), "an earlier entry was modified"
    assert [entry["session"] for entry in journal.read()] == [1, 2, 3, 4, 5]


def test_the_journal_offers_no_way_to_rewrite_history():
    public = {name for name in dir(Journal) if not name.startswith("_")}
    assert public == {"append", "read", "sessions", "verify"}


def test_entries_with_newlines_and_unicode_stay_on_one_line(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    journal.append("session", T0, "t", summary="line one\nline two", note="étape terminée ✔")
    raw = path.read_text(encoding="utf-8")
    assert raw.count("\n") == 1
    assert journal.read()[0]["summary"] == "line one\nline two"
    assert "étape terminée ✔" in raw  # stored readable, not \\u-escaped


def test_filter_by_slug_and_kind(tmp_path):
    journal = Journal(tmp_path / "journal.jsonl")
    journal.append("plan", T0, "one")
    journal.append("session", T0, "one", session=1)
    journal.append("plan", T0, "two")
    journal.append("session", T0, "two", session=1)
    journal.append("answer", T0, "two", text="yes")
    assert [e["seq"] for e in journal.read(slug="one")] == [1, 2]
    assert [e["seq"] for e in journal.read(kind="session")] == [2, 4]
    assert [e["seq"] for e in journal.sessions("two")] == [4]
    assert journal.read(slug="nope") == []


def test_unknown_kind_is_refused(tmp_path):
    with pytest.raises(JournalError, match="unknown journal entry kind"):
        Journal(tmp_path / "journal.jsonl").append("edit", T0, "t")


def test_verify_detects_a_removed_line(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    for number in range(1, 4):
        journal.append("session", T0, "t", session=number)
    journal.verify()
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    with pytest.raises(JournalError, match="not intact"):
        journal.verify()


def test_a_corrupt_line_is_reported_with_its_line_number(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    journal.append("plan", T0, "t")
    with open(path, "a") as handle:
        handle.write("{broken\n")
    with pytest.raises(JournalError, match="line 2"):
        journal.read()


def test_append_repairs_a_missing_trailing_newline(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = Journal(path)
    journal.append("plan", T0, "t")
    path.write_text(path.read_text().rstrip("\n"))  # as if a write was cut short
    journal.append("session", T0, "t", session=1)
    assert [entry["seq"] for entry in journal.read()] == [1, 2]


def test_sequence_continues_across_instances(tmp_path):
    path = tmp_path / "journal.jsonl"
    Journal(path).append("plan", T0, "t")
    assert Journal(path).append("session", T0, "t", session=1)["seq"] == 2
