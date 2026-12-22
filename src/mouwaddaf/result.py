"""Parsing what an agent says at the end of a working session."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .errors import BackendError

_FENCED = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.S)
MAX_FIELD = 4000


@dataclass(frozen=True)
class SessionResult:
    status: str  # "done" | "blocked"
    summary: str
    next: str = ""
    question: str = ""
    manager_summary: str = ""


def _candidates(text: str):
    """JSON objects found in ``text``, most likely (latest) first."""
    for match in reversed(list(_FENCED.finditer(text))):
        try:
            yield json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
    decoder = json.JSONDecoder()
    position = text.rfind("{")
    while position >= 0:
        try:
            value, _ = decoder.raw_decode(text, position)
            yield value
        except json.JSONDecodeError:
            pass
        position = text.rfind("{", 0, position)


def parse_session_result(text: str) -> SessionResult:
    """Extract and validate the closing JSON object of a session.

    Raises :class:`BackendError` when there is none or when it is malformed:
    a session whose outcome cannot be established is treated as failed, never
    reported as done.
    """
    if not isinstance(text, str) or not text.strip():
        raise BackendError("the agent returned no output")
    for value in _candidates(text):
        if isinstance(value, dict) and value.get("status") in ("done", "blocked"):
            return _validate(value)
    raise BackendError(
        'the agent did not end with a JSON result ({"status": "done" | "blocked", ...})'
    )


def _text(value: dict, key: str) -> str:
    raw = value.get(key, "")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise BackendError(f'the agent\'s result has a non-text "{key}"')
    return " ".join(raw.split())[:MAX_FIELD]


def _validate(value: dict) -> SessionResult:
    result = SessionResult(
        status=value["status"],
        summary=_text(value, "summary"),
        next=_text(value, "next"),
        question=_text(value, "question"),
        manager_summary=_text(value, "manager_summary"),
    )
    if not result.summary:
        raise BackendError('the agent\'s result has an empty "summary"')
    if result.status == "blocked" and not result.question:
        raise BackendError('the agent reported "blocked" without a question')
    return result
