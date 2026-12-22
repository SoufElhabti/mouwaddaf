"""Discord webhook notifier. Messages over 2000 characters are split."""

from __future__ import annotations

from ..clock import Clock
from ..config import DISCORD_ENV
from ..report import Report
from .base import Delivery, Notifier, NotifyError, post_json, webhook_url

DISCORD_LIMIT = 2000


def discord_text(report: Report) -> str:
    """The report as Discord markdown (one string, before splitting)."""

    def code(text: str) -> str:
        return f"`{text}`"

    parts = [
        f"**{report.headline}**",
        *report.meta_lines,
        "",
        f"**{report.heading('a')}**",
        *report.done_lines(code=code),
        "",
        f"**{report.heading('b')}**",
        *report.next_lines(),
        "",
        f"**{report.heading('c')}**",
        report.manager_text,
    ]
    return "\n".join(parts)


def split_message(text: str, limit: int = DISCORD_LIMIT) -> list[str]:
    """Split ``text`` into pieces of at most ``limit`` characters.

    Splits between lines where possible, then between words, and only as a
    last resort inside a word. The pieces, joined in order, carry all of the
    original text.
    """
    if limit < 1:
        raise ValueError("limit must be positive")
    if len(text) <= limit:
        return [text] if text.strip() else []
    pieces: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                pieces.append(current)
                current = ""
            cut = line.rfind(" ", 0, limit + 1)
            if cut <= 0:
                cut = limit
            pieces.append(line[:cut])
            line = line[cut:].lstrip(" ")
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            pieces.append(current)
            current = line
        else:
            current = candidate
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece.strip()]


def discord_payloads(report: Report) -> list[dict]:
    """One webhook body per message, in sending order."""
    return [
        {
            "username": "mouwaddaf",
            "content": piece,
            # Report text comes from an agent: never let it ping people.
            "allowed_mentions": {"parse": []},
        }
        for piece in split_message(discord_text(report))
    ]


class DiscordNotifier(Notifier):
    name = "discord"

    def __init__(self, env: dict[str, str], clock: Clock):
        self._env = env
        self._clock = clock

    def send(self, report: Report) -> Delivery:
        payloads = discord_payloads(report)
        try:
            url = webhook_url(self._env, DISCORD_ENV)
            for payload in payloads:
                post_json(url, payload, self._clock)
        except NotifyError as exc:
            return Delivery(self.name, False, str(exc))
        return Delivery(self.name, True, f"{len(payloads)} message(s)")
