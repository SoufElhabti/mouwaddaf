"""Shared fixtures: a temp git repo, a fake clock, a local webhook server."""

from __future__ import annotations

import json
import subprocess
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mouwaddaf.clock import FakeClock
from mouwaddaf.config import DISCORD_ENV, SLACK_ENV
from mouwaddaf.engine import Engine, init_project

MONDAY_0850 = datetime(2026, 1, 5, 8, 50)  # a Monday, ten minutes before work starts


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch):
    """No test may depend on, or leak into, the developer's own setup."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.delenv(SLACK_ENV, raising=False)
    monkeypatch.delenv(DISCORD_ENV, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with one commit on ``main``."""
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test Developer")
    git(root, "config", "user.email", "dev@example.test")
    git(root, "config", "commit.gpgsign", "false")
    (root / "README.md").write_text("# project\n", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-q", "-m", "initial commit")
    return root


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(MONDAY_0850)


@pytest.fixture
def make_engine(repo: Path, clock: FakeClock):
    """Initialise ``.mouwaddaf`` with the mock backend and return an Engine factory.

    Calling the factory again gives a brand-new Engine on the same directory:
    exactly what a second ``mouwaddaf`` process would be.
    """
    initialised = {"done": False}

    def factory(
        notifiers: tuple[str, ...] = ("file",),
        env: dict[str, str] | None = None,
        config_edits: dict[str, str] | None = None,
        **kwargs,
    ) -> Engine:
        if not initialised["done"]:
            paths = init_project(repo, backend="mock", notifiers=notifiers)
            if config_edits:
                text = paths.config.read_text(encoding="utf-8")
                for old, new in config_edits.items():
                    assert old in text, f"config template has no {old!r}"
                    text = text.replace(old, new)
                paths.config.write_text(text, encoding="utf-8")
            initialised["done"] = True
        return Engine(repo, clock=kwargs.pop("clock", clock), env=env or {}, **kwargs)

    return factory


class WebhookServer:
    """Stands in for Slack and Discord. Records every POST it receives."""

    def __init__(self, clock: FakeClock | None = None):
        self.requests: list[dict] = []
        self.clock = clock
        self.fail_next: list[int] = []  # status codes to answer with, in order
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 (http.server naming)
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                if recorder.fail_next:
                    status = recorder.fail_next.pop(0)
                    self.send_response(status)
                    if status == 429:
                        self.send_header("Retry-After", "0")
                    self.end_headers()
                    return
                recorder.requests.append(
                    {
                        "path": self.path,
                        "json": json.loads(body),
                        "content_type": self.headers.get("Content-Type"),
                        "at": recorder.clock.now() if recorder.clock else None,
                    }
                )
                self.send_response(204 if self.path.startswith("/discord") else 200)
                self.end_headers()
                if not self.path.startswith("/discord"):
                    self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    @property
    def slack_url(self) -> str:
        return self.base + "/slack/T000/B000/slack-secret-token-xyz"

    @property
    def discord_url(self) -> str:
        return self.base + "/discord/webhooks/123456/discord-secret-token-xyz"

    def env(self) -> dict[str, str]:
        return {SLACK_ENV: self.slack_url, DISCORD_ENV: self.discord_url}

    def for_path(self, prefix: str) -> list[dict]:
        return [request for request in self.requests if request["path"].startswith(prefix)]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def webhooks(clock: FakeClock):
    server = WebhookServer(clock)
    yield server
    server.close()
