"""Pluggable agent backends: claude, codex, command, mock."""

from __future__ import annotations

from ..clock import Clock
from ..config import BackendConfig
from ..errors import ConfigError
from .base import PLAN, WORK, Backend, Request
from .claude import ClaudeBackend
from .codex import CodexBackend
from .command import CommandBackend
from .mock import MockBackend

__all__ = [
    "PLAN",
    "WORK",
    "Backend",
    "ClaudeBackend",
    "CodexBackend",
    "CommandBackend",
    "MockBackend",
    "Request",
    "make_backend",
]


def make_backend(cfg: BackendConfig, clock: Clock) -> Backend:
    if cfg.name == "claude":
        return ClaudeBackend(cfg.claude)
    if cfg.name == "codex":
        return CodexBackend(cfg.codex)
    if cfg.name == "command":
        return CommandBackend(cfg.command)
    if cfg.name == "mock":
        return MockBackend(cfg.mock, clock)
    raise ConfigError(f"unknown backend {cfg.name!r}")
