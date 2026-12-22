"""Agent backends: command lines, output handling, the mock's determinism."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from mouwaddaf.backends import (
    PLAN,
    WORK,
    ClaudeBackend,
    CodexBackend,
    CommandBackend,
    MockBackend,
    Request,
    make_backend,
)
from mouwaddaf.backends.claude import extract_result
from mouwaddaf.backends.command import render_command
from mouwaddaf.clock import FakeClock
from mouwaddaf.config import (
    BackendConfig,
    ClaudeConfig,
    CodexConfig,
    CommandConfig,
    MockConfig,
)
from mouwaddaf.errors import BackendError
from mouwaddaf.plan import parse_agent_plan
from mouwaddaf.prompts import header, plan_prompt
from mouwaddaf.result import parse_session_result

from .conftest import MONDAY_0850

RESULT_JSON = '{"status": "done", "summary": "Did the thing.", "manager_summary": "It works. All good."}'


def fake_cli(tmp_path: Path, name: str, body: str) -> str:
    """An executable Python script standing in for an agent CLI."""
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\nimport json, os, sys\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


# ---- claude


def test_claude_work_command_line():
    argv = ClaudeBackend(ClaudeConfig()).argv(WORK)
    assert argv == [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        "Read,Edit,Write,Glob,Grep,Bash",
    ]


def test_claude_planning_is_read_only():
    argv = ClaudeBackend(ClaudeConfig()).argv(PLAN)
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep"


def test_claude_model_and_extra_args():
    cfg = ClaudeConfig(bin="/opt/claude", model="sonnet", extra_args=("--max-budget-usd", "2"))
    argv = ClaudeBackend(cfg).argv(WORK)
    assert argv[0] == "/opt/claude"
    assert argv[-4:] == ["--model", "sonnet", "--max-budget-usd", "2"]


@pytest.mark.parametrize("mode", [PLAN, WORK])
def test_claude_never_resumes_a_conversation(mode):
    argv = ClaudeBackend(ClaudeConfig()).argv(mode)
    assert "--no-session-persistence" in argv
    assert not {"-c", "--continue", "-r", "--resume", "--fork-session"} & set(argv)


def test_claude_envelope_parsing():
    assert extract_result(json.dumps({"type": "result", "is_error": False, "result": "hello"})) == "hello"
    events = [{"type": "system"}, {"type": "result", "result": "from list"}]
    assert extract_result(json.dumps(events)) == "from list"
    assert extract_result("plain text output") == "plain text output"
    with pytest.raises(BackendError, match="reported an error"):
        extract_result(json.dumps({"is_error": True, "result": "Credit balance is too low"}))
    with pytest.raises(BackendError, match="without a result"):
        extract_result(json.dumps({"subtype": "error_max_turns"}))


def test_claude_runs_the_cli_with_the_prompt_on_stdin(tmp_path):
    cli = fake_cli(
        tmp_path,
        "claude",
        "prompt = sys.stdin.read()\n"
        "print(json.dumps({'type': 'result', 'is_error': False,\n"
        "    'result': json.dumps({'argv': sys.argv[1:], 'prompt': prompt, 'cwd': os.getcwd()})}))",
    )
    backend = ClaudeBackend(ClaudeConfig(bin=cli))
    reply = json.loads(backend.run(Request(WORK, "the prompt text", tmp_path, timeout=30)))
    assert reply["prompt"] == "the prompt text"
    assert reply["argv"][0] == "-p" and "the prompt text" not in reply["argv"]
    assert Path(reply["cwd"]).resolve() == tmp_path.resolve()


# ---- codex


def test_codex_work_command_line():
    argv = CodexBackend(CodexConfig()).argv(WORK, "/tmp/out.txt")
    assert argv == [
        "codex",
        "exec",
        "--sandbox",
        "workspace-write",
        "--ephemeral",
        "--skip-git-repo-check",
        "--color",
        "never",
        "--output-last-message",
        "/tmp/out.txt",
        "-",
    ]


def test_codex_planning_is_read_only_and_model_is_optional():
    argv = CodexBackend(CodexConfig(model="gpt-5", extra_args=("--oss",))).argv(PLAN, "o")
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[-4:] == ["--model", "gpt-5", "--oss", "-"]


@pytest.mark.parametrize("mode", [PLAN, WORK])
def test_codex_never_resumes_a_conversation(mode):
    argv = CodexBackend(CodexConfig()).argv(mode, "o")
    assert "--ephemeral" in argv
    assert not {"resume", "fork", "--last"} & set(argv)


def test_codex_reads_the_last_message_file(tmp_path):
    cli = fake_cli(
        tmp_path,
        "codex",
        "out = sys.argv[sys.argv.index('--output-last-message') + 1]\n"
        "open(out, 'w').write('FINAL: ' + sys.stdin.read())\n"
        "print('noisy progress log')",
    )
    backend = CodexBackend(CodexConfig(bin=cli))
    assert backend.run(Request(WORK, "do it", tmp_path, timeout=30)) == "FINAL: do it"


def test_codex_falls_back_to_stdout_when_no_message_file_is_written(tmp_path):
    cli = fake_cli(tmp_path, "codex", "print('answer on stdout')")
    backend = CodexBackend(CodexConfig(bin=cli))
    assert backend.run(Request(WORK, "p", tmp_path, timeout=30)).strip() == "answer on stdout"


# ---- command


def test_command_template_quotes_the_prompt():
    prompt = "it's a `tricky` $HOME \"prompt\"; rm -rf /\nsecond line {prompt}"
    command = render_command("agent --msg {prompt} --mode {mode}", prompt, "/tmp/p.md", "work")
    assert command.endswith("--mode work")
    # The shell must hand the prompt back byte for byte, with nothing executed.
    import subprocess

    echoed = subprocess.run(
        render_command("printf %s {prompt}", prompt, "/tmp/p.md", "work"),
        shell=True,
        capture_output=True,
        text=True,
    ).stdout
    assert echoed == prompt


def test_command_backend_runs_in_the_session_directory(tmp_path):
    backend = CommandBackend(CommandConfig(template="cat {prompt_file}; echo; pwd; echo {mode}"))
    out = backend.run(Request(WORK, "prompt from a file", tmp_path, timeout=30)).splitlines()
    assert out[0] == "prompt from a file"
    assert Path(out[1]).resolve() == tmp_path.resolve()
    assert out[2] == "work"


def test_command_backend_can_plan_with_a_different_command(tmp_path):
    cfg = CommandConfig(template="echo work {prompt}", plan_template="echo plan {prompt}")
    backend = CommandBackend(cfg)
    assert backend.run(Request(PLAN, "x", tmp_path, timeout=30)).strip() == "plan x"
    assert backend.run(Request(WORK, "x", tmp_path, timeout=30)).strip() == "work x"


def test_command_backend_passes_the_environment(tmp_path):
    backend = CommandBackend(CommandConfig(template="echo $MARKER {prompt}"))
    env = {"PATH": "/usr/bin:/bin", "MARKER": "from-env"}
    assert backend.run(Request(WORK, "p", tmp_path, timeout=30, env=env)).strip() == "from-env p"


# ---- failures common to all subprocess backends


def test_missing_program_is_a_clear_error(tmp_path):
    backend = ClaudeBackend(ClaudeConfig(bin=str(tmp_path / "no-such-claude")))
    with pytest.raises(BackendError, match="was not found"):
        backend.run(Request(WORK, "p", tmp_path, timeout=30))


def test_non_zero_exit_is_an_error_with_the_tail_of_stderr(tmp_path):
    backend = CommandBackend(CommandConfig(template="echo {prompt} >/dev/null; echo kaboom >&2; exit 3"))
    with pytest.raises(BackendError, match="status 3: kaboom"):
        backend.run(Request(WORK, "p", tmp_path, timeout=30))


def test_a_session_that_runs_over_its_budget_is_stopped(tmp_path):
    backend = CommandBackend(CommandConfig(template="sleep 5; echo {prompt}"))
    with pytest.raises(BackendError, match="time budget"):
        backend.run(Request(WORK, "p", tmp_path, timeout=0.3))


def test_silent_command_is_an_error(tmp_path):
    backend = CommandBackend(CommandConfig(template="true {prompt}"))
    with pytest.raises(BackendError, match="printed nothing"):
        backend.run(Request(WORK, "p", tmp_path, timeout=30))


# ---- mock


def work_request(cwd: Path, chunk: int = 1, total: int = 3, answer=None, language="en") -> Request:
    prompt = header(
        {
            "mode": "work",
            "session": chunk,
            "chunk_id": chunk,
            "chunk_title": f"Title {chunk}",
            "total_chunks": total,
            "task": "The task",
            "language": language,
            "answer": answer,
        }
    )
    return Request(WORK, prompt + "\n\nrest of the prompt", cwd)


def mock(**cfg) -> MockBackend:
    return MockBackend(MockConfig(**cfg), FakeClock(MONDAY_0850))


@pytest.mark.parametrize("count", [3, 5, 8])
def test_mock_plan_is_valid_and_deterministic(tmp_path, count):
    request = Request(PLAN, plan_prompt("Build a thing", 45, "en"), tmp_path)
    first = mock(chunks=count).run(request)
    assert first == mock(chunks=count).run(request)
    chunks = parse_agent_plan(first)
    assert len(chunks) == count
    assert chunks[0]["title"] == "Set up the groundwork"
    assert not list(tmp_path.iterdir()), "planning must not touch the repository"


def test_mock_work_edits_files_predictably(tmp_path):
    reply = mock().run(work_request(tmp_path, chunk=1))
    result = parse_session_result(reply)
    assert result.status == "done"
    assert "mouwaddaf_mock/chunk-01.md" in result.summary
    assert (tmp_path / "mouwaddaf_mock" / "chunk-01.md").read_text() == (
        "# Step 1 of 3: Title 1\n\nTask: The task\n"
    )
    assert (tmp_path / "WORKLOG.md").read_text() == "# Work log\n\n- step 1/3: Title 1\n"

    mock().run(work_request(tmp_path, chunk=2))
    assert (tmp_path / "WORKLOG.md").read_text() == (
        "# Work log\n\n- step 1/3: Title 1\n- step 2/3: Title 2\n"
    )
    assert sorted(p.name for p in (tmp_path / "mouwaddaf_mock").iterdir()) == [
        "chunk-01.md",
        "chunk-02.md",
    ]


def test_mock_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    assert mock().run(work_request(a, chunk=2)) == mock().run(work_request(b, chunk=2))
    assert (a / "WORKLOG.md").read_bytes() == (b / "WORKLOG.md").read_bytes()


def test_mock_asks_a_question_then_proceeds_once_answered(tmp_path):
    blocked = parse_session_result(mock(block_on=(2,)).run(work_request(tmp_path, chunk=2)))
    assert blocked.status == "blocked" and blocked.question
    assert not list(tmp_path.iterdir()), "a blocked mock session changes nothing"

    answered = mock(block_on=(2,)).run(work_request(tmp_path, chunk=2, answer="Keep it."))
    assert parse_session_result(answered).status == "done"
    assert "Keep it." in (tmp_path / "mouwaddaf_mock" / "chunk-02.md").read_text()


def test_mock_speaks_the_report_language(tmp_path):
    french = parse_session_result(mock().run(work_request(tmp_path, language="fr")))
    assert french.summary.startswith("Étape 1 sur 3 terminée")
    darija = parse_session_result(mock().run(work_request(tmp_path, chunk=2, language="darija")))
    assert darija.summary.startswith("Kemmelt l-marhala 2 men 3")


def test_mock_work_time_goes_through_the_clock(tmp_path):
    clock = FakeClock(MONDAY_0850)
    MockBackend(MockConfig(work_seconds=2.5), clock).run(work_request(tmp_path))
    assert clock.monotonic() == 2.5


# ---- the factory


def test_make_backend_picks_the_configured_backend():
    clock = FakeClock(MONDAY_0850)
    assert isinstance(make_backend(BackendConfig(name="claude"), clock), ClaudeBackend)
    assert isinstance(make_backend(BackendConfig(name="codex"), clock), CodexBackend)
    assert isinstance(make_backend(BackendConfig(name="mock"), clock), MockBackend)
    command = BackendConfig(name="command", command=CommandConfig(template="x {prompt}"))
    assert isinstance(make_backend(command, clock), CommandBackend)


# ---- parsing the end-of-session result


def test_result_from_a_fenced_block_at_the_end():
    text = f"I did some work.\n\n```json\n{RESULT_JSON}\n```\n"
    result = parse_session_result(text)
    assert (result.status, result.summary) == ("done", "Did the thing.")
    assert result.manager_summary == "It works. All good."


def test_result_from_bare_json_and_from_trailing_json():
    assert parse_session_result(RESULT_JSON).status == "done"
    assert parse_session_result("Notes {not json} here.\n" + RESULT_JSON).summary == "Did the thing."


def test_the_last_result_wins():
    early = '```json\n{"status": "blocked", "summary": "draft", "question": "q?"}\n```'
    assert parse_session_result(early + "\nActually:\n```json\n" + RESULT_JSON + "\n```").status == "done"


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "no output"),
        ("All done, everything works!", "did not end with a JSON result"),
        ('{"status": "finished", "summary": "x"}', "did not end with a JSON result"),
        ('{"status": "done", "summary": ""}', 'empty "summary"'),
        ('{"status": "done", "summary": ["a"]}', "non-text"),
        ('{"status": "blocked", "summary": "stuck"}', "without a question"),
    ],
)
def test_unusable_results_are_errors_never_successes(text, message):
    with pytest.raises(BackendError, match=message):
        parse_session_result(text)
