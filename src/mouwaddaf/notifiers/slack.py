"""Slack incoming-webhook notifier (Block Kit payload)."""

from __future__ import annotations

from ..clock import Clock
from ..config import SLACK_ENV
from ..report import Report
from .base import Delivery, Notifier, NotifyError, post_json, webhook_url

SECTION_LIMIT = 2900  # Slack rejects section text over 3000 characters
HEADER_LIMIT = 150


def escape(text: str) -> str:
    """Slack mrkdwn needs only these three characters escaped."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _section(heading: str, lines: list[str]) -> dict:
    body = "\n".join(escape(line) for line in lines)
    text = _clip(f"*{escape(heading)}*\n{body}", SECTION_LIMIT)
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def slack_payload(report: Report) -> dict:
    """The JSON body sent to the webhook. ``text`` is the notification fallback."""

    def code(text: str) -> str:
        return f"`{text}`"

    done_lines = [escape(line) for line in report.done_lines(code=code)]
    done_text = _clip(f"*{escape(report.heading('a'))}*\n" + "\n".join(done_lines), SECTION_LIMIT)
    return {
        "text": report.render_text(),
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": _clip(report.headline, HEADER_LIMIT),
                    "emoji": True,
                },
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": _clip(escape(line), SECTION_LIMIT)}
                    for line in report.meta_lines
                ],
            },
            {"type": "section", "text": {"type": "mrkdwn", "text": done_text}},
            _section(report.heading("b"), report.next_lines()),
            {"type": "divider"},
            _section(report.heading("c"), [report.manager_text]),
        ],
    }


class SlackNotifier(Notifier):
    name = "slack"

    def __init__(self, env: dict[str, str], clock: Clock):
        self._env = env
        self._clock = clock

    def send(self, report: Report) -> Delivery:
        try:
            url = webhook_url(self._env, SLACK_ENV)
            status = post_json(url, slack_payload(report), self._clock)
        except NotifyError as exc:
            return Delivery(self.name, False, str(exc))
        return Delivery(self.name, True, f"HTTP {status}")
