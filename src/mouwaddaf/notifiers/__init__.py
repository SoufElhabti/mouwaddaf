"""Report notifiers: Slack, Discord, console and file."""

from __future__ import annotations

from pathlib import Path
from typing import TextIO

from ..clock import Clock
from ..config import ReportConfig
from ..report import Report
from .base import SECRET_ENV_VARS, Delivery, Notifier, redact
from .discord import DiscordNotifier, discord_payloads, discord_text, split_message
from .local import ConsoleNotifier, FileNotifier, file_text
from .slack import SlackNotifier, slack_payload

__all__ = [
    "SECRET_ENV_VARS",
    "ConsoleNotifier",
    "Delivery",
    "DiscordNotifier",
    "FileNotifier",
    "Notifier",
    "SlackNotifier",
    "build_notifiers",
    "discord_payloads",
    "discord_text",
    "file_text",
    "redact",
    "send_report",
    "slack_payload",
    "split_message",
]


def build_notifiers(
    cfg: ReportConfig,
    state_dir: Path,
    env: dict[str, str],
    clock: Clock,
    stream: TextIO | None = None,
) -> list[Notifier]:
    notifiers: list[Notifier] = []
    for name in cfg.notifiers:
        if name == "slack":
            notifiers.append(SlackNotifier(env, clock))
        elif name == "discord":
            notifiers.append(DiscordNotifier(env, clock))
        elif name == "console":
            notifiers.append(ConsoleNotifier(stream))
        elif name == "file":
            path = Path(cfg.file).expanduser()
            notifiers.append(FileNotifier(path if path.is_absolute() else state_dir / path))
    return notifiers


def send_report(report: Report, notifiers: list[Notifier], env: dict[str, str]) -> list[Delivery]:
    """Hand ``report`` to every notifier. A failing notifier never stops the others."""
    deliveries = []
    for notifier in notifiers:
        try:
            delivery = notifier.send(report)
        except Exception as exc:  # a notifier bug must not lose the session
            delivery = Delivery(notifier.name, False, f"unexpected {type(exc).__name__}")
        deliveries.append(
            Delivery(delivery.notifier, delivery.ok, redact(delivery.detail, env))
        )
    return deliveries
