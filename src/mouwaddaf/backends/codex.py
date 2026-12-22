"""Codex CLI, non-interactive.

Flags used (checked against ``codex exec --help``, codex-cli 0.179):

``exec``                         run non-interactively
``--sandbox``                    ``read-only`` while planning; configurable
                                 (default ``workspace-write``) while working
``--ephemeral``                  no session files, so nothing can be resumed
``--skip-git-repo-check``        the session directory is a git worktree
``--color never``                plain output
``-o/--output-last-message``     file that receives the agent's final message
``-m/--model``                   optional
``-``                            read the prompt from stdin
"""

from __future__ import annotations

import os
import tempfile

from ..config import CodexConfig
from ..errors import BackendError
from .base import PLAN, Backend, Request, run_process


class CodexBackend(Backend):
    name = "codex"

    def __init__(self, cfg: CodexConfig):
        self.cfg = cfg

    def argv(self, mode: str, output_file: str) -> list[str]:
        sandbox = "read-only" if mode == PLAN else self.cfg.sandbox
        argv = [
            self.cfg.bin,
            "exec",
            "--sandbox",
            sandbox,
            "--ephemeral",
            "--skip-git-repo-check",
            "--color",
            "never",
            "--output-last-message",
            output_file,
        ]
        if self.cfg.model:
            argv += ["--model", self.cfg.model]
        argv += list(self.cfg.extra_args)
        argv.append("-")
        return argv

    def run(self, request: Request) -> str:
        handle, output_file = tempfile.mkstemp(prefix="mouwaddaf-codex-", suffix=".txt")
        os.close(handle)
        try:
            stdout = run_process(
                self.argv(request.mode, output_file),
                request,
                stdin=request.prompt,
                label="codex",
            )
            with open(output_file, encoding="utf-8", errors="replace") as result:
                message = result.read()
        finally:
            try:
                os.unlink(output_file)
            except OSError:
                pass
        text = message if message.strip() else stdout
        if not text.strip():
            raise BackendError("codex: finished without a final message")
        return text
