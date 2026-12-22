"""End to end: temp git repo, mock backend, fake clock, local Slack and Discord."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import datetime, time
from pathlib import Path

import mouwaddaf
from mouwaddaf import schedule
from mouwaddaf.clock import FakeClock
from mouwaddaf.config import DIR_NAME, load_config
from mouwaddaf.journal import Journal

from .conftest import MONDAY_0850, WebhookServer, git

TASK = "Add a /health endpoint with tests"


def test_three_chunks_three_commits_three_journal_entries_three_reports(
    repo, clock, webhooks, make_engine
):
    out = io.StringIO()
    engine = make_engine(
        notifiers=("slack", "discord", "file"),
        env=webhooks.env(),
        config_edits={"work_seconds = 0.0": "work_seconds = 240.0"},  # 4 minutes of "work"
        out=out,
    )
    cfg = load_config(repo / DIR_NAME / "config.toml")
    base = git(repo, "rev-parse", "main")

    plan = engine.start(TASK)
    assert plan.total == 3 and plan.branch == "mouwaddaf/add-a-health-endpoint-with-tests"
    assert not webhooks.requests, "starting a task sends nothing"

    assert engine.run() == 0  # the foreground loop, driven entirely by the fake clock

    plan = engine.load_plan()
    assert plan.complete

    # ---- 3 commits, on the work branch only
    log = git(repo, "log", "--reverse", "--format=%H %s", f"main..{plan.branch}").splitlines()
    assert [line.split(" ", 1)[1] for line in log] == [
        "mouwaddaf(1/3): Set up the groundwork",
        "mouwaddaf(2/3): Build the core piece",
        "mouwaddaf(3/3): Cover the edge cases",
    ]
    commits = [line.split(" ", 1)[0] for line in log]
    assert git(repo, "rev-parse", "main") == base, "main must not move"
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "status", "--porcelain") == "", "the developer's checkout is untouched"
    assert not (repo / "WORKLOG.md").exists()
    assert git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes") == ""  # never pushed

    # ---- 3 journal entries, in order, matching git
    journal = Journal(repo / DIR_NAME / "journal.jsonl")
    journal.verify()
    sessions = journal.sessions(plan.slug)
    assert [entry["session"] for entry in sessions] == [1, 2, 3]
    assert [entry["chunk_id"] for entry in sessions] == [1, 2, 3]
    assert [entry["status"] for entry in sessions] == ["done", "done", "done"]
    assert [entry["commit"] for entry in sessions] == commits
    assert [entry["started_at"] for entry in sessions] == [
        "2026-01-05T09:00:00",
        "2026-01-05T13:30:00",
        "2026-01-05T17:15:00",
    ]
    assert all(entry["agent_seconds"] == 240.0 for entry in sessions)
    for number, entry in enumerate(sessions, start=1):
        paths = {item["path"] for item in entry["files"]}
        assert paths == {"WORKLOG.md", f"mouwaddaf_mock/chunk-{number:02d}.md"}

    # the journal entry is written before the report goes out
    kinds = [(entry["kind"], entry.get("session")) for entry in journal.read(slug=plan.slug)]
    assert kinds == [
        ("plan", None),
        ("session", 1),
        ("report", 1),
        ("session", 2),
        ("report", 2),
        ("session", 3),
        ("report", 3),
    ]
    for entry in journal.read(kind="report"):
        assert [d["notifier"] for d in entry["deliveries"]] == ["slack", "discord", "file"]
        assert all(d["ok"] for d in entry["deliveries"])

    # ---- 3 reports per channel, in order, each with the N+1 section
    slack = webhooks.for_path("/slack/")
    discord = webhooks.for_path("/discord/")
    assert len(slack) == 3 and len(discord) == 3
    for number, (slack_request, discord_request) in enumerate(zip(slack, discord), start=1):
        text = slack_request["json"]["text"]
        content = discord_request["json"]["content"]
        for body in (text, content):
            assert f"Session {number} · Step {number}/3" in body
            assert commits[number - 1][:7] in body
            assert f"mouwaddaf_mock/chunk-{number:02d}.md" in body
            a, b, c = body.index("(a) "), body.index("(b) "), body.index("(c) For your N+1")
            assert a < b < c
            manager = body[c:].split("\n", 1)[1].strip()
            assert manager.count(".") >= 2 and len(manager) > 40
            # only this session's work: no other session's commit or file
            for other in range(1, 4):
                if other != number:
                    assert commits[other - 1][:7] not in body
                    assert f"chunk-{other:02d}.md" not in body
        blocks = slack_request["json"]["blocks"]
        assert blocks[-1]["text"]["text"].startswith("*(c) For your N+1*")
    assert "Final session report: task complete" in slack[2]["json"]["text"]
    assert "Next session: Mon 5 Jan, 13:30, step 2 of 3" in slack[0]["json"]["text"]

    # ---- none sent outside working hours (or during lunch)
    arrival_times = [request["at"] for request in webhooks.requests]
    assert arrival_times == sorted(arrival_times)
    for at in arrival_times:
        assert at.date() == MONDAY_0850.date()
        assert schedule.in_working_hours(at, cfg.schedule), f"report sent at {at}"
        assert time(9, 0) <= at.time() <= time(18, 0)
        assert not time(12, 30) <= at.time() < time(13, 30)
    assert [at.strftime("%H:%M") for at in arrival_times[::2]] == ["09:04", "13:34", "17:19"]

    # ---- the file notifier got the same three reports
    reports_file = (repo / DIR_NAME / "reports.md").read_text(encoding="utf-8")
    assert reports_file.count("### (c) For your N+1") == 3

    # ---- webhook URLs are nowhere on disk and nowhere in the output
    for secret in ("slack-secret-token-xyz", "discord-secret-token-xyz", webhooks.base):
        assert secret not in out.getvalue()
        for path in (repo / DIR_NAME).rglob("*"):
            if path.is_file():
                assert secret.encode() not in path.read_bytes(), f"{secret} leaked into {path}"

    # ---- inspect tells the true story
    data = engine.inspect()
    assert [row["agent_seconds"] for row in data["sessions"]] == [240.0, 240.0, 240.0]
    assert data["totals"]["agent_seconds"] == 720.0
    assert [row["waited_seconds"] for row in data["sessions"]] == [
        10 * 60,  # 08:50 -> 09:00
        4 * 3600 + 26 * 60,  # 09:04 -> 13:30
        3 * 3600 + 41 * 60,  # 13:34 -> 17:15
    ]


def test_reports_wait_for_working_hours_when_started_at_night(repo, webhooks, make_engine):
    """Start on Friday evening: nothing may be sent before Monday 09:00."""
    friday_evening = FakeClock(datetime(2026, 1, 9, 19, 30))
    server = WebhookServer(friday_evening)
    try:
        engine = make_engine(
            notifiers=("slack", "discord"), env=server.env(), clock=friday_evening, out=io.StringIO()
        )
        cfg = load_config(repo / DIR_NAME / "config.toml")
        engine.start(TASK)
        assert engine.run() == 0
        assert len(server.for_path("/slack/")) == 3 and len(server.for_path("/discord/")) == 3
        for request in server.requests:
            assert request["at"] >= datetime(2026, 1, 12, 9, 0), "sent before Monday morning"
            assert schedule.in_working_hours(request["at"], cfg.schedule)
    finally:
        server.close()


def test_the_real_cli_with_a_simulated_clock(repo, webhooks):
    """The installed entry point, separate processes, a real (scaled) clock."""
    src = str(Path(mouwaddaf.__file__).resolve().parent.parent)
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": src,
        "NO_PROXY": "127.0.0.1,localhost",
        "HOME": str(repo.parent),
        **webhooks.env(),
    }

    def cli(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "mouwaddaf", *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    assert cli("init", "--backend", "mock", "--notifiers", "slack,discord,file").returncode == 0
    config = repo / DIR_NAME / "config.toml"
    text = config.read_text()
    text = text.replace("time_scale = 1.0", "time_scale = 2000.0")
    text = text.replace('sim_start = ""', 'sim_start = "2026-01-05T08:55"')
    text = text.replace('pacing = "spread"', 'pacing = "asap"')
    config.write_text(text)

    started = cli("start", TASK)
    assert started.returncode == 0, started.stderr
    assert "3 chunks, one session each" in started.stdout

    # One cron-style tick: depending on the simulated minute it either runs the
    # first session or reports that nothing is due. Both are fine; it must exit 0.
    tick = cli("tick")
    assert tick.returncode == 0, tick.stderr
    assert "session 1" in tick.stdout or "nothing due" in tick.stdout

    ran = cli("run")
    assert ran.returncode == 0, ran.stderr
    assert "task complete" in ran.stdout
    assert "slack-secret-token-xyz" not in ran.stdout + ran.stderr

    status = json.loads(cli("status", "--json").stdout)
    assert (status["state"], status["done"], status["total"]) == ("complete", 3, 3)
    assert git(repo, "rev-list", "--count", f"main..{status['branch']}") == "3"

    inspect = cli("inspect").stdout
    assert "True timeline" in inspect and "Agent really worked" in inspect
    assert len(webhooks.for_path("/slack/")) == 3 and len(webhooks.for_path("/discord/")) == 3
    for request in webhooks.for_path("/slack/"):
        assert "(c) For your N+1" in request["json"]["text"]

    refused = cli("answer", "nothing to answer")
    assert refused.returncode == 1 and "not waiting for an answer" in refused.stderr
