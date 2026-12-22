"""Engine behaviour: questions, failures, git safety, timing rules."""

from __future__ import annotations

import io
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from mouwaddaf import gitops
from mouwaddaf.backends import PLAN, WORK, MockBackend
from mouwaddaf.clock import FakeClock
from mouwaddaf.config import DIR_NAME, DISCORD_ENV, SLACK_ENV, MockConfig
from mouwaddaf.engine import (
    BUSY,
    COMPLETE,
    IDLE,
    NO_TASK,
    SESSION,
    WAITING_ANSWER,
    Engine,
    init_project,
)
from mouwaddaf.errors import BackendError, GitError, MouwaddafError, PlanError
from mouwaddaf.journal import Journal
from mouwaddaf.locks import FileLock
from mouwaddaf.notifiers import SECRET_ENV_VARS
from mouwaddaf.prompts import parse_header
from mouwaddaf.views import fmt_duration, render_inspect, render_status

from .conftest import MONDAY_0850, git
from .helpers import ScriptedBackend, done_reply

TASK = "Add login"


def at(hhmm: str, day: int = 5) -> datetime:
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return datetime(2026, 1, day, hours, minutes)


def mock_backend(clock, **cfg) -> MockBackend:
    return MockBackend(MockConfig(**cfg), clock)


def run_next(engine, clock):
    """Jump to the next scheduled session and run it."""
    clock.set(engine.load_plan().next_chunk.scheduled_at)
    outcome = engine.tick()
    assert outcome.state == SESSION, outcome
    return outcome.entry


def sessions(repo: Path) -> list[dict]:
    return Journal(repo / DIR_NAME / "journal.jsonl").read(kind="session")


def reports_text(repo: Path) -> str:
    return (repo / DIR_NAME / "reports.md").read_text(encoding="utf-8")


# ---- init / start


def test_init_creates_the_four_files_and_hides_them_from_git(repo):
    paths = init_project(repo)
    assert sorted(p.name for p in paths.state_dir.iterdir()) == [
        "config.toml",
        "journal.jsonl",
        "plan.json",
        "task.md",
    ]
    assert paths.journal.read_text() == "" and paths.plan.read_text() == "{}\n"
    assert git(repo, "status", "--porcelain") == ""
    with pytest.raises(MouwaddafError, match="already exists"):
        init_project(repo)


def test_init_force_rewrites_config_but_keeps_the_journal(repo):
    paths = init_project(repo)
    paths.journal.write_text('{"seq":1}\n')
    paths.config.write_text("garbage")
    init_project(repo, backend="mock", force=True)
    assert 'name = "mock"' in paths.config.read_text()
    assert paths.journal.read_text() == '{"seq":1}\n'


def test_init_works_from_a_subdirectory_and_needs_a_git_repo(repo, tmp_path):
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)
    assert init_project(sub).root.resolve() == repo.resolve()
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    with pytest.raises(GitError, match="not inside a git repository"):
        init_project(outside)


def test_engine_requires_init(repo):
    with pytest.raises(MouwaddafError, match="mouwaddaf init"):
        Engine(repo)


def test_start_writes_task_plan_journal_and_creates_the_branch(make_engine, clock, repo):
    engine = make_engine()
    plan = engine.start(TASK)
    assert (repo / DIR_NAME / "task.md").read_text() == TASK + "\n"
    assert plan.branch == "mouwaddaf/add-login" and plan.base_branch == "main"
    assert plan.base_commit == git(repo, "rev-parse", "main")
    assert git(repo, "rev-parse", plan.branch) == plan.base_commit
    assert [c.scheduled_at for c in plan.chunks] == [at("09:00"), at("13:30"), at("17:15")]
    [entry] = Journal(repo / DIR_NAME / "journal.jsonl").read()
    assert entry["kind"] == "plan" and entry["task"] == TASK and len(entry["chunks"]) == 3
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "status", "--porcelain") == ""


def test_start_can_take_the_task_from_task_md(make_engine, repo):
    engine = make_engine()
    with pytest.raises(MouwaddafError, match="no task given"):
        engine.start()
    (repo / DIR_NAME / "task.md").write_text("Write the docs\n\nWith examples.\n")
    plan = engine.start()
    assert plan.task == "Write the docs\n\nWith examples." and plan.slug == "write-the-docs"


def test_start_needs_a_commit_to_branch_from(tmp_path, clock):
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q", "-b", "main")
    init_project(empty, backend="mock")
    with pytest.raises(GitError, match="no commits yet"):
        Engine(empty, clock=clock, env={}).start(TASK)


def test_start_refuses_to_overwrite_a_task_in_progress(make_engine, clock, repo):
    engine = make_engine()
    engine.start(TASK)
    with pytest.raises(MouwaddafError, match="still in progress"):
        engine.start("Another task")
    plan = engine.start("Another task", force=True)
    assert plan.slug == "another-task"
    kinds = [entry["kind"] for entry in Journal(repo / DIR_NAME / "journal.jsonl").read()]
    assert kinds == ["plan", "abandon", "plan"]


def test_a_second_task_with_the_same_name_gets_its_own_branch(make_engine, clock):
    engine = make_engine()
    first = engine.start(TASK)
    for _ in range(3):
        run_next(engine, clock)
    second = engine.start(TASK)
    assert (first.branch, second.branch) == ("mouwaddaf/add-login", "mouwaddaf/add-login-2")
    run_next(engine, clock)
    assert gitops.count_commits(engine.paths.root, "main", second.branch) == 1


def test_an_invalid_plan_is_sent_back_with_the_reason(make_engine, clock):
    backend = ScriptedBackend(
        plan_steps=[lambda request: "Sure! Here is my plan: do everything."],
        fallback=mock_backend(clock),
    )
    plan = make_engine(backend=backend).start(TASK)
    assert plan.total == 3
    first, second = backend.prompts(PLAN)
    assert "previous reply was rejected" not in first
    assert "Your previous reply was rejected: the reply is not a single JSON object" in second


def test_start_gives_up_after_three_invalid_plans(make_engine, repo):
    backend = ScriptedBackend(plan_steps=[lambda request: '{"chunks": []}'] * 3)
    with pytest.raises(PlanError, match="did not produce a valid plan after 3 attempts"):
        make_engine(backend=backend).start(TASK)
    assert Journal(repo / DIR_NAME / "journal.jsonl").read() == []
    assert not gitops.branch_exists(repo, "mouwaddaf/add-login")


# ---- tick: when a session may run


def test_tick_without_a_task(make_engine):
    assert make_engine().tick().state == NO_TASK


def test_tick_before_the_scheduled_time_does_nothing(make_engine, clock, repo):
    engine = make_engine()
    engine.start(TASK)
    outcome = engine.tick()
    assert outcome.state == IDLE and outcome.next_at == at("09:00")
    assert sessions(repo) == []


@pytest.mark.parametrize(
    "now, expected_next",
    [
        (datetime(2026, 1, 5, 20, 0), datetime(2026, 1, 6, 9, 0)),  # evening
        (datetime(2026, 1, 5, 12, 40), datetime(2026, 1, 5, 13, 30)),  # lunch
        (datetime(2026, 1, 5, 17, 40), datetime(2026, 1, 6, 9, 0)),  # too late to finish
        (datetime(2026, 1, 10, 10, 0), datetime(2026, 1, 12, 9, 0)),  # Saturday
    ],
)
def test_an_overdue_session_never_runs_outside_working_time(
    make_engine, clock, repo, now, expected_next
):
    engine = make_engine()
    engine.start(TASK)
    clock.set(now)
    outcome = engine.tick()
    assert outcome.state == IDLE and outcome.next_at == expected_next
    assert sessions(repo) == [] and not (repo / DIR_NAME / "reports.md").exists()
    assert engine.load_plan().chunks[0].scheduled_at == expected_next


def test_an_overdue_session_runs_as_soon_as_it_is_working_time(make_engine, clock, repo):
    engine = make_engine()
    engine.start(TASK)
    clock.set(at("10:20"))  # the laptop was closed at 09:00
    assert engine.tick().state == SESSION
    assert sessions(repo)[0]["started_at"] == "2026-01-05T10:20:00"


def test_min_gap_is_kept_after_a_late_session(make_engine, clock):
    engine = make_engine(config_edits={'pacing = "spread"': 'pacing = "asap"'})
    engine.start(TASK)  # 09:00, 10:15, 11:30
    clock.set(at("10:10"))
    engine.tick()  # first session, late
    plan = engine.load_plan()
    assert plan.chunks[1].scheduled_at == at("10:40")  # 10:10 + 30 minutes, not 10:15
    clock.set(at("10:39"))
    assert engine.tick().state == IDLE


def test_a_late_start_gets_a_shorter_budget(make_engine, clock):
    backend = ScriptedBackend(fallback=mock_backend(clock))
    engine = make_engine(backend=backend)
    engine.start(TASK)
    clock.set(at("09:00"))
    engine.tick()
    clock.set(at("17:25"))  # ten minutes late for a slot that must end by 18:00
    for _ in range(2):
        engine.tick()
    work = [request for request in backend.requests if request.mode == WORK]
    # one minute of every slot is kept for committing and sending the report
    assert work[0].timeout == 44 * 60
    assert work[1].timeout == 34 * 60


def test_only_one_session_runs_at_a_time(make_engine, clock, repo):
    engine = make_engine()
    engine.start(TASK)
    clock.set(at("09:00"))
    with FileLock(repo / DIR_NAME / "lock"):
        assert engine.tick().state == BUSY
        assert engine.status()["state"] == "working"
        with pytest.raises(MouwaddafError, match="a session is running"):
            engine.answer("x")
    assert engine.tick().state == SESSION


# ---- questions and answers


def test_blocked_agent_asks_waits_and_resumes_after_the_answer(make_engine, clock, repo):
    engine = make_engine(config_edits={"block_on = []": "block_on = [2]"})
    plan = engine.start(TASK)
    run_next(engine, clock)

    blocked = run_next(engine, clock)
    assert blocked["status"] == "blocked" and blocked["chunk_id"] == 2
    assert blocked["question"].startswith("Before I start step 2")
    assert blocked["commit"] is None
    text = reports_text(repo)
    assert "Question from your agent" in text
    assert f"Question for you: {blocked['question']}" in text

    # While waiting, nothing runs, however much time passes.
    clock.set(at("16:00"))
    waiting = engine.tick()
    assert waiting.state == WAITING_ANSWER and "waiting for your answer" in waiting.message
    clock.set(at("11:00", day=6))
    assert engine.tick().state == WAITING_ANSWER
    assert len(sessions(repo)) == 2
    assert engine.status()["state"] == "blocked"
    assert all(c.scheduled_at is None for c in engine.load_plan().chunks if c.status != "done")

    after = engine.answer("  Keep the current behaviour.  ")
    assert after.blocked_chunk is None
    assert [c.scheduled_at for c in after.chunks[1:]] == [at("11:00", day=6), at("17:15", day=6)]
    answer = Journal(repo / DIR_NAME / "journal.jsonl").read(kind="answer")[0]
    assert answer["text"] == "Keep the current behaviour." and answer["chunk_id"] == 2
    assert answer["question"] == blocked["question"]

    resumed = run_next(engine, clock)
    assert (resumed["chunk_id"], resumed["status"], resumed["session"]) == (2, "done", 3)
    run_next(engine, clock)
    assert engine.tick().state == COMPLETE
    assert gitops.count_commits(repo, "main", plan.branch) == 3
    worktree = repo / DIR_NAME / "worktree"
    assert "Keep the current behaviour." in (worktree / "mouwaddaf_mock/chunk-02.md").read_text()


def test_the_answer_reaches_the_agent_through_the_prompt(make_engine, clock):
    backend = ScriptedBackend(fallback=mock_backend(clock, block_on=(1,)))
    engine = make_engine(backend=backend)
    engine.start(TASK)
    run_next(engine, clock)
    engine.answer("Use the blue one.")
    run_next(engine, clock)
    first, second = backend.prompts(WORK)
    assert parse_header(first)["answer"] is None
    assert parse_header(second)["answer"] == "Use the blue one."
    assert "> Use the blue one." in second
    assert "the developer answered about chunk 1: Use the blue one." in second


def test_answer_is_refused_when_nobody_asked(make_engine):
    engine = make_engine()
    with pytest.raises(MouwaddafError, match="no task"):
        engine.answer("hello")
    engine.start(TASK)
    with pytest.raises(MouwaddafError, match="not waiting for an answer"):
        engine.answer("hello")
    with pytest.raises(MouwaddafError, match="answer is empty"):
        engine.answer("   ")


def test_partial_work_of_a_blocked_session_is_kept_as_a_wip_commit(make_engine, clock, repo):
    def half_done(request):
        (request.cwd / "draft.txt").write_text("half of it\n")
        return '{"status": "blocked", "summary": "Wrote a draft.", "question": "A or B?"}'

    engine = make_engine(backend=ScriptedBackend([half_done], fallback=mock_backend(clock)))
    plan = engine.start(TASK)
    entry = run_next(engine, clock)
    assert entry["status"] == "blocked" and entry["files"] == [{"status": "A", "path": "draft.txt"}]
    assert git(repo, "log", "-1", "--format=%s", plan.branch) == "mouwaddaf(wip 1/3): Set up the groundwork"
    assert engine.load_plan().done_count == 0


# ---- failures


def test_a_failed_session_is_discarded_reported_and_retried(make_engine, clock, repo):
    def crash(request):
        (request.cwd / "half-written.txt").write_text("junk")
        (request.cwd / "README.md").write_text("mangled")
        raise BackendError("claude: exited with status 1: overloaded")

    backend = ScriptedBackend([crash], fallback=mock_backend(clock))
    engine = make_engine(backend=backend)
    plan = engine.start(TASK)
    failed = run_next(engine, clock)

    assert failed["status"] == "failed" and failed["commit"] is None and failed["files"] == []
    assert failed["error"] == "claude: exited with status 1: overloaded"
    worktree = repo / DIR_NAME / "worktree"
    assert not (worktree / "half-written.txt").exists()
    assert (worktree / "README.md").read_text() == "# project\n"
    assert gitops.count_commits(repo, "main", plan.branch) == 0

    text = reports_text(repo)
    assert "Session did not complete" in text
    assert "Nothing was completed in this session: claude: exited with status 1: overloaded." in text
    assert "Commit:" not in text

    after = engine.load_plan()
    assert after.chunks[0].status == "pending" and after.chunks[0].attempts == 1
    assert after.chunks[0].scheduled_at >= at("09:30")  # retried after the minimum gap

    retried = run_next(engine, clock)
    assert (retried["chunk_id"], retried["status"], retried["session"]) == (1, "done", 2)


def test_an_unparseable_reply_is_a_failure_not_a_success(make_engine, clock, repo):
    def chatty(request):
        (request.cwd / "work.txt").write_text("real work, but no result block")
        return "All done! Everything works great."

    engine = make_engine(backend=ScriptedBackend([chatty], fallback=mock_backend(clock)))
    plan = engine.start(TASK)
    entry = run_next(engine, clock)
    assert entry["status"] == "failed" and "did not end with a JSON result" in entry["error"]
    assert gitops.count_commits(repo, "main", plan.branch) == 0
    assert engine.load_plan().done_count == 0


def test_repeated_failures_turn_into_a_question(make_engine, clock, repo):
    backend = ScriptedBackend(
        [BackendError("codex: exited with status 2: no credits")] * 3, fallback=mock_backend(clock)
    )
    engine = make_engine(backend=backend)
    engine.start(TASK)
    for _ in range(3):
        run_next(engine, clock)
    plan = engine.load_plan()
    assert plan.blocked_chunk.id == 1
    assert "failed 3 times in a row" in plan.blocked_chunk.question
    assert "no credits" in plan.blocked_chunk.question
    assert engine.tick().state == WAITING_ANSWER
    assert "Question for you: This step failed 3 times" in reports_text(repo)

    engine.answer("Credits are topped up, try again.")
    assert engine.load_plan().chunks[0].attempts == 0
    assert run_next(engine, clock)["status"] == "done"


def test_done_without_changes_is_reported_honestly(make_engine, clock, repo):
    backend = ScriptedBackend(
        [lambda request: done_reply("Checked: it was already in place.")],
        fallback=mock_backend(clock),
    )
    engine = make_engine(backend=backend)
    plan = engine.start(TASK)
    entry = run_next(engine, clock)
    assert entry["status"] == "done" and entry["commit"] is None
    assert gitops.count_commits(repo, "main", plan.branch) == 0
    assert "No commit: no file was changed in this session." in reports_text(repo)
    assert engine.load_plan().done_count == 1


def test_secrets_in_error_messages_are_redacted(make_engine, clock, repo):
    secret = "https://hooks.slack.com/services/T0/B0/abcdefSECRET"
    backend = ScriptedBackend([BackendError(f"agent printed {secret}")], fallback=mock_backend(clock))
    engine = make_engine(backend=backend, env={SLACK_ENV: secret})
    engine.start(TASK)
    run_next(engine, clock)
    for path in (repo / DIR_NAME).rglob("*"):
        if path.is_file():
            assert b"SECRET" not in path.read_bytes(), path


# ---- git safety


def test_the_agents_own_commits_are_folded_into_one(make_engine, clock, repo):
    def committing_agent(request):
        for name in ("one.txt", "two.txt"):
            (request.cwd / name).write_text(name)
            subprocess.run(["git", "add", "-A"], cwd=request.cwd, check=True)
            subprocess.run(
                ["git", "-c", "user.name=agent", "-c", "user.email=a@b.c", "commit", "-qm", name],
                cwd=request.cwd,
                check=True,
            )
        (request.cwd / "three.txt").write_text("uncommitted")
        return done_reply("Added three files.")

    engine = make_engine(backend=ScriptedBackend([committing_agent], fallback=mock_backend(clock)))
    plan = engine.start(TASK)
    entry = run_next(engine, clock)
    assert gitops.count_commits(repo, "main", plan.branch) == 1
    assert {item["path"] for item in entry["files"]} == {"one.txt", "two.txt", "three.txt"}
    assert git(repo, "log", "-1", "--format=%s", plan.branch) == "mouwaddaf(1/3): Set up the groundwork"
    assert "Added three files." in git(repo, "log", "-1", "--format=%b", plan.branch)


def test_an_agent_that_switches_branch_fails_and_main_is_untouched(make_engine, clock, repo):
    def rogue(request):
        subprocess.run(["git", "checkout", "-q", "-b", "sneaky"], cwd=request.cwd, check=True)
        (request.cwd / "evil.txt").write_text("x")
        return done_reply()

    base = git(repo, "rev-parse", "main")
    engine = make_engine(backend=ScriptedBackend([rogue], fallback=mock_backend(clock)))
    plan = engine.start(TASK)
    entry = run_next(engine, clock)
    assert entry["status"] == "failed" and "refusing to commit" in entry["error"]
    assert git(repo, "rev-parse", "main") == base
    assert git(repo, "rev-parse", plan.branch) == base
    assert run_next(engine, clock)["status"] == "done"  # the worktree was repaired
    assert gitops.current_branch(repo / DIR_NAME / "worktree") == plan.branch


def test_work_never_lands_on_the_developers_branch_or_checkout(make_engine, clock, repo):
    (repo / "notes.txt").write_text("my own uncommitted notes\n")
    base = git(repo, "rev-parse", "main")
    engine = make_engine()
    plan = engine.start(TASK)
    for _ in range(3):
        run_next(engine, clock)
    assert git(repo, "rev-parse", "main") == base
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert (repo / "notes.txt").read_text() == "my own uncommitted notes\n"
    assert git(repo, "status", "--porcelain") == "?? notes.txt"
    assert gitops.count_commits(repo, "main", plan.branch) == 3


def test_commits_are_refused_on_any_branch_that_is_not_mouwaddafs(repo):
    with pytest.raises(GitError, match="not a mouwaddaf/"):
        gitops.commit_session(repo / DIR_NAME / "worktree", "main", "HEAD", "msg")
    with pytest.raises(GitError, match="not a mouwaddaf/"):
        gitops.ensure_worktree(repo, repo / DIR_NAME / "worktree", "main", "HEAD")
    with pytest.raises(GitError, match="not mouwaddaf's own worktree"):
        gitops.reset_worktree(repo, "HEAD")


def test_checking_out_the_work_branch_yourself_gives_a_clear_error(make_engine, clock, repo):
    engine = make_engine()
    plan = engine.start(TASK)
    git(repo, "worktree", "remove", "--force", str(repo / DIR_NAME / "worktree"))
    git(repo, "checkout", "-q", plan.branch)
    clock.set(at("09:00"))
    with pytest.raises(GitError, match="switch to another branch"):
        engine.tick()
    git(repo, "checkout", "-q", "main")
    assert engine.tick().state == SESSION  # and it recovers once the branch is free


def test_the_agent_cannot_push(make_engine, clock, repo, tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    engine = make_engine()
    plan = engine.start(TASK)
    run_next(engine, clock)
    worktree = repo / DIR_NAME / "worktree"
    base_env = dict(os.environ)

    guarded = subprocess.run(
        ["git", "push", "origin", plan.branch],
        cwd=worktree,
        env=engine._agent_env() | {"PATH": base_env["PATH"], "HOME": base_env.get("HOME", "")},
        capture_output=True,
        text=True,
    )
    assert guarded.returncode != 0
    assert "pushing is disabled during agent sessions" in guarded.stderr
    assert git(remote, "for-each-ref") == "", "nothing reached the remote"

    # The guard lives only in the agent's environment: the developer can push.
    assert subprocess.run(["git", "push", "-q", "origin", plan.branch], cwd=repo).returncode == 0


def test_the_agent_environment_has_no_webhook_secrets(make_engine):
    env = {SLACK_ENV: "https://hooks.slack.com/x", DISCORD_ENV: "https://discord.com/y", "KEEP": "1"}
    agent_env = make_engine(env=env)._agent_env()
    assert not set(SECRET_ENV_VARS) & set(agent_env)
    assert agent_env["KEEP"] == "1"
    assert agent_env["GIT_CONFIG_KEY_0"] == "core.hooksPath"


def test_commits_work_without_a_configured_git_identity(make_engine, clock, repo, monkeypatch):
    git(repo, "config", "--unset", "user.name")
    git(repo, "config", "--unset", "user.email")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("HOME", str(repo.parent))
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    engine = make_engine()
    plan = engine.start(TASK)
    assert run_next(engine, clock)["status"] == "done"
    assert git(repo, "log", "-1", "--format=%an <%ae>", plan.branch) == "mouwaddaf <mouwaddaf@localhost>"


# ---- status and inspect


def test_status_reads_the_newspaper_between_sessions(make_engine, clock):
    engine = make_engine()
    assert engine.status()["state"] == NO_TASK
    assert "no task yet" in render_status(engine.status())
    engine.start(TASK)
    run_next(engine, clock)

    clock.set(at("10:30"))
    status = engine.status()
    assert status["state"] == "idle" and status["activity"] == "reading the newspaper"
    assert status["next_session_at"] == "2026-01-05T13:30:00"
    assert status["next_in_seconds"] == 3 * 3600
    text = render_status(status)
    assert "1/3 chunks done" in text
    assert "Mon 10:30 - reading the newspaper" in text
    assert "session at Mon 13:30 (in 3h 00m)" in text
    assert "[x] 1. Set up the groundwork" in text and "[>] 2. Build the core piece" in text

    clock.set(at("12:45"))
    assert engine.status()["activity"] == "reading the newspaper over lunch"
    clock.set(at("14:00"))  # the 13:30 session was missed and can still run today
    assert "a session is due" in engine.status()["activity"]
    clock.set(at("21:00"))  # too late for today: it will move to tomorrow morning
    night = engine.status()
    assert night["activity"] == "off the clock, reading the newspaper at home"
    assert night["next_session_at"] == "2026-01-06T09:00:00"


def test_status_newspaper_is_localised(make_engine, clock):
    engine = make_engine(config_edits={'language = "en"': 'language = "darija"'})
    engine.start(TASK)
    run_next(engine, clock)
    clock.set(at("10:30"))
    assert engine.status()["activity"] == "kay9ra l-jarida"


def test_status_when_blocked_and_when_complete(make_engine, clock):
    engine = make_engine(config_edits={"block_on = []": "block_on = [1]"})
    engine.start(TASK)
    run_next(engine, clock)
    text = render_status(engine.status())
    assert "waiting for your answer" in text and "Question: Before I start step 1" in text
    assert "[?] 1. Set up the groundwork" in text
    engine.answer("Go ahead.")
    for _ in range(3):
        run_next(engine, clock)
    done = engine.status()
    assert done["state"] == "complete" and done["next_session_at"] is None
    assert "3/3 chunks done" in render_status(done)


def test_inspect_shows_real_agent_time_against_waiting_time(make_engine, clock):
    engine = make_engine(
        config_edits={"work_seconds = 0.0": "work_seconds = 90.0", "block_on = []": "block_on = [2]"}
    )
    assert "no task yet" in render_inspect(engine.inspect())
    engine.start(TASK)
    assert "No session has run yet." in render_inspect(engine.inspect())
    run_next(engine, clock)  # 09:00 -> 09:01:30
    run_next(engine, clock)  # 13:30, blocked
    clock.set(at("14:30"))
    engine.answer("Yes.")  # waited 58m30s for the answer
    run_next(engine, clock)
    run_next(engine, clock)

    data = engine.inspect()
    rows = data["sessions"]
    assert [row["status"] for row in rows] == ["done", "blocked", "done", "done"]
    assert [row["agent_seconds"] for row in rows] == [90.0] * 4
    assert rows[0]["waited_seconds"] == 600
    assert rows[2]["waited_for_answer_seconds"] == 58 * 60 + 30
    assert rows[2]["waited_seconds"] >= rows[2]["waited_for_answer_seconds"]
    totals = data["totals"]
    assert totals["agent_seconds"] == 360.0
    assert totals["waited_seconds"] == sum(row["waited_seconds"] for row in rows)
    assert 0 < totals["agent_share"] < 0.05

    text = render_inspect(data)
    assert "True timeline: Add login" in text
    assert "Agent really worked: 6m 00s (real time, 4 session(s))" in text
    assert "was spent waiting for your answer" in text
    assert "Share of the elapsed time the agent was actually working:" in text
    assert "time_scale" not in text  # real time: no simulation footnote


def test_inspect_explains_a_simulated_clock(make_engine, repo):
    fast = FakeClock(MONDAY_0850, time_scale=540)
    engine = make_engine(clock=fast, config_edits={"work_seconds = 0.0": "work_seconds = 0.5"})
    engine.start(TASK)
    assert engine.run() == 0
    data = engine.inspect()
    assert data["totals"]["agent_seconds"] == 1.5
    assert data["totals"]["waited_real_seconds"] == pytest.approx(
        data["totals"]["waited_seconds"] / 540, abs=0.01
    )
    assert "(time_scale 540: that wait took" in render_inspect(data)


@pytest.mark.parametrize(
    "seconds, text",
    [(0, "0.0s"), (0.64, "0.6s"), (42, "42s"), (303, "5m 03s"), (8040, "2h 14m"), (273600, "3d 4h")],
)
def test_fmt_duration(seconds, text):
    assert fmt_duration(seconds) == text


# ---- run loop


def test_run_sleeps_through_the_clock_until_the_work_is_done(make_engine, clock, repo):
    out = io.StringIO()
    engine = make_engine(out=out)
    engine.start(TASK)
    assert engine.run() == 0
    assert clock.now() >= at("17:15") and clock.now() < at("18:00")
    assert sum(clock.sleeps) == pytest.approx((clock.now() - MONDAY_0850).total_seconds())
    log = out.getvalue()
    assert log.count("reading the newspaper... next session at") == 3
    assert "session 3 done" in log and "task complete: all 3 chunks are done. Going home." in log


def test_run_without_a_task_exits_with_an_error_code(make_engine):
    out = io.StringIO()
    assert make_engine(out=out).run() == 1
    assert "no task yet" in out.getvalue()


def test_run_picks_up_an_answer_given_from_another_terminal(make_engine, clock):
    engine = make_engine(config_edits={"block_on = []": "block_on = [1]"}, out=io.StringIO())
    engine.start(TASK)
    other_terminal = make_engine()
    original_sleep = clock.sleep
    answered = []

    def sleep_and_maybe_answer(seconds):
        original_sleep(seconds)
        if not answered and other_terminal.load_plan().blocked_chunk is not None:
            other_terminal.answer("Yes, go ahead.")
            answered.append(clock.now())

    clock.sleep = sleep_and_maybe_answer
    assert engine.run() == 0
    assert answered and engine.load_plan().complete


def test_week_long_task_spans_days_and_skips_the_weekend(make_engine, clock):
    engine = make_engine(
        config_edits={"chunks = 3": "chunks = 8", 'pacing = "spread"': 'pacing = "asap"'},
        clock=clock,
        out=io.StringIO(),
    )
    clock.set(datetime(2026, 1, 9, 15, 0))  # Friday afternoon
    engine.start(TASK)
    assert engine.run() == 0
    days = sorted({datetime.fromisoformat(e["started_at"]).date() for e in sessions(engine.paths.root)})
    assert [day.isoformat() for day in days] == ["2026-01-09", "2026-01-12"]
    assert clock.now() - datetime(2026, 1, 9, 15, 0) > timedelta(days=2)
