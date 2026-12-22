"""The command line, driven in-process with an injected clock."""

from __future__ import annotations

import io
import json
from datetime import datetime

import pytest

from mouwaddaf import __version__
from mouwaddaf.cli import main
from mouwaddaf.config import DIR_NAME

from .conftest import git


@pytest.fixture
def cli(repo, clock):
    def run(*args: str) -> tuple[int, str]:
        out = io.StringIO()
        code = main(["-C", str(repo), *args], clock=clock, env={}, out=out)
        return code, out.getvalue()

    return run


def test_version_and_help(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"mouwaddaf {__version__}"
    out = io.StringIO()
    assert main([], out=out) == 0
    for command in ("init", "start", "run", "tick", "status", "inspect", "answer"):
        assert command in out.getvalue()


def test_full_flow_through_the_cli(cli, repo, clock):
    code, out = cli("init", "--backend", "mock", "--language", "fr", "--notifiers", "console,file")
    assert code == 0 and "journal.jsonl" in out and 'mouwaddaf start "<task>"' in out

    code, out = cli("start", "Ajouter une page de contact")
    assert code == 0
    assert "Branch: mouwaddaf/ajouter-une-page-de-contact (from main at" in out
    assert "1. Mon 09:00  Set up the groundwork" in out

    code, out = cli("tick")
    assert (code, out) == (0, "mouwaddaf: nothing due; next session at Mon 09:00\n")

    code, out = cli("status")
    assert code == 0 and "0/3 chunks done" in out

    clock.set(datetime(2026, 1, 5, 9, 0))
    code, out = cli("tick")
    assert code == 0
    assert "(a) Ce qui a été fait pendant cette session" in out  # console notifier, in French
    assert "(c) Pour votre N+1" in out
    assert "session 1 done: commit" in out

    code, out = cli("run")
    assert code == 0 and "task complete" in out

    code, out = cli("status", "--json")
    data = json.loads(out)
    assert (data["state"], data["done"], data["total"]) == ("complete", 3, 3)
    assert git(repo, "rev-list", "--count", f"main..{data['branch']}") == "3"

    code, out = cli("inspect")
    assert code == 0 and "True timeline: Ajouter une page de contact" in out
    code, out = cli("inspect", "--json")
    assert len(json.loads(out)["sessions"]) == 3


def test_question_and_answer_through_the_cli(cli, repo, clock):
    cli("init", "--backend", "mock", "--notifiers", "file")
    config = repo / DIR_NAME / "config.toml"
    config.write_text(config.read_text().replace("block_on = []", "block_on = [1]"))
    cli("start", "Add search")
    clock.set(datetime(2026, 1, 5, 9, 0))
    cli("tick")
    code, out = cli("tick")
    assert code == 0 and "waiting for your answer on chunk 1" in out
    code, out = cli("status")
    assert 'Answer with: mouwaddaf answer "..."' in out
    clock.set(datetime(2026, 1, 5, 10, 0))
    code, out = cli("answer", "Keep it as it is.")
    assert code == 0
    assert out == "Answer recorded. The agent picks the work back up at Mon 10:00 (chunk 1/3).\n"
    code, out = cli("tick")
    assert "session 2 done" in out


def test_errors_are_one_line_and_exit_1(cli, repo, capsys):
    code, _ = cli("status")
    assert code == 1
    assert capsys.readouterr().err == (
        f"mouwaddaf: error: no .mouwaddaf/ directory in {repo.resolve()}. Run `mouwaddaf init` first.\n"
    )
    cli("init", "--backend", "mock")
    assert cli("init")[0] == 1
    assert "already exists" in capsys.readouterr().err
    assert cli("init", "--force", "--notifiers", "console,pigeon")[0] == 1
    assert "unknown notifier(s): pigeon" in capsys.readouterr().err
    assert cli("answer", "hello")[0] == 1
    assert "no task" in capsys.readouterr().err


def test_invalid_config_is_reported_not_crashed(cli, repo, capsys):
    cli("init", "--backend", "mock")
    config = repo / DIR_NAME / "config.toml"
    config.write_text(config.read_text().replace('work_end = "18:00"', 'work_end = "07:00"'))
    assert cli("status")[0] == 1
    assert "work_start must be earlier than work_end" in capsys.readouterr().err


def test_outside_a_git_repository(tmp_path, capsys):
    assert main(["-C", str(tmp_path), "init"]) == 1
    assert "not inside a git repository" in capsys.readouterr().err
