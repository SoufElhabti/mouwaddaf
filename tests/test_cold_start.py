"""Cold start: a session knows the task, the plan and the journal. Nothing else."""

from __future__ import annotations

import builtins
import shutil
from datetime import timedelta
from pathlib import Path

from mouwaddaf.backends import WORK, MockBackend
from mouwaddaf.config import DIR_NAME, MockConfig
from mouwaddaf.engine import SESSION
from mouwaddaf.prompts import CONTEXT_FILES, parse_header, read_context, work_prompt

from .helpers import ScriptedBackend

TASK = "Add a health check"


def start(make_engine, clock, **kwargs):
    recorder = ScriptedBackend(fallback=MockBackend(MockConfig(), clock))
    engine = make_engine(backend=recorder, **kwargs)
    engine.start(TASK)
    return engine, recorder


def run_next_session(engine, clock):
    plan = engine.load_plan()
    clock.set(plan.next_chunk.scheduled_at)
    outcome = engine.tick()
    assert outcome.state == SESSION
    return outcome.entry


def test_context_is_read_from_exactly_three_files(make_engine, clock, repo, monkeypatch):
    engine, _ = start(make_engine, clock)
    run_next_session(engine, clock)
    state_dir = repo / DIR_NAME

    opened: set[str] = set()
    real_open = builtins.open
    real_read_text = Path.read_text

    def spy_open(file, *args, **kwargs):
        opened.add(str(file))
        return real_open(file, *args, **kwargs)

    def spy_read_text(self, *args, **kwargs):
        opened.add(str(self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "read_text", spy_read_text)
    context = read_context(state_dir)
    monkeypatch.undo()

    assert {Path(name).name for name in opened} == set(CONTEXT_FILES)
    assert set(CONTEXT_FILES) == {"task.md", "plan.json", "journal.jsonl"}
    assert all(Path(name).parent == state_dir for name in opened)
    assert context.task == TASK and context.plan.total == 3 and len(context.journal) >= 2


def test_the_prompt_depends_only_on_those_three_files(make_engine, clock, repo, tmp_path):
    engine, _ = start(make_engine, clock)
    run_next_session(engine, clock)
    state_dir = repo / DIR_NAME

    elsewhere = tmp_path / "another-machine"
    elsewhere.mkdir()
    for name in CONTEXT_FILES:
        shutil.copy(state_dir / name, elsewhere / name)

    original = work_prompt(read_context(state_dir), "en")
    rebuilt = work_prompt(read_context(elsewhere), "en")
    assert original == rebuilt
    assert original == work_prompt(read_context(state_dir), "en")  # and it is stable


def test_a_fresh_process_gets_the_same_prompt_as_the_files_dictate(make_engine, clock, repo):
    first_engine, recorder = start(make_engine, clock)
    run_next_session(first_engine, clock)

    # A new Engine is what the next `mouwaddaf tick` process would be: it shares
    # nothing with the first one except the files on disk.
    second_engine = make_engine(backend=recorder)
    assert second_engine is not first_engine
    expected = work_prompt(read_context(repo / DIR_NAME), "en")
    run_next_session(second_engine, clock)

    prompts = recorder.prompts(WORK)
    assert len(prompts) == 2
    assert prompts[1] == expected


def test_the_second_session_learns_about_the_first_only_through_the_journal(
    make_engine, clock, repo
):
    engine, recorder = start(make_engine, clock)
    first_entry = run_next_session(engine, clock)
    run_next_session(make_engine(backend=recorder), clock)

    first_prompt, second_prompt = recorder.prompts(WORK)
    assert "(empty: this is the first session)" in first_prompt
    assert first_entry["summary"] not in first_prompt

    assert "You are starting cold" in second_prompt
    assert first_entry["summary"] in second_prompt
    assert first_entry["commit"][:7] in second_prompt
    assert "mouwaddaf_mock/chunk-01.md" in second_prompt
    assert parse_header(second_prompt)["chunk_id"] == 2
    assert parse_header(second_prompt)["session"] == 2
    assert "[done] Set up the groundwork" in second_prompt
    assert "[THIS SESSION] Build the core piece" in second_prompt
    assert "[later] Cover the edge cases" in second_prompt


def test_each_session_does_exactly_one_chunk(make_engine, clock, repo):
    engine, recorder = start(make_engine, clock)
    for expected_chunk in (1, 2, 3):
        entry = run_next_session(make_engine(backend=recorder), clock)
        assert entry["chunk_id"] == expected_chunk
        assert engine.load_plan().done_count == expected_chunk
    for number, prompt in enumerate(recorder.prompts(WORK), start=1):
        assert f"Do exactly one chunk: chunk {number} of 3" in prompt
        assert "Do only this chunk." in prompt


def test_editing_the_task_file_changes_what_the_next_session_reads(make_engine, clock, repo):
    engine, recorder = start(make_engine, clock)
    run_next_session(engine, clock)
    task_file = repo / DIR_NAME / "task.md"
    task_file.write_text(TASK + "\n\nExtra detail: reply in JSON.\n", encoding="utf-8")
    run_next_session(make_engine(backend=recorder), clock)
    first_prompt, second_prompt = recorder.prompts(WORK)
    assert "Extra detail: reply in JSON." in second_prompt
    assert "Extra detail" not in first_prompt


def test_the_journal_of_another_task_is_not_part_of_the_context(make_engine, clock, repo):
    engine, recorder = start(make_engine, clock)
    for _ in range(3):
        run_next_session(engine, clock)
    clock.set(clock.now() + timedelta(days=1))
    engine.start("A completely different task")
    run_next_session(engine, clock)
    newest = recorder.prompts(WORK)[-1]
    assert "(empty: this is the first session)" in newest
    assert TASK not in newest and "chunk-03.md" not in newest
