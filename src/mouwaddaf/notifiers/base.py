"""Notifier plumbing: the interface, the HTTP helper and secret redaction."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import __version__
from ..clock import Clock
from ..config import DISCORD_ENV, SLACK_ENV
from ..report import Report

SECRET_ENV_VARS = (SLACK_ENV, DISCORD_ENV)
HTTP_TIMEOUT = 15
MAX_RETRY_WAIT = 5.0
USER_AGENT = f"mouwaddaf/{__version__}"


@dataclass(frozen=True)
class Delivery:
    notifier: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict:
        return {"notifier": self.notifier, "ok": self.ok, "detail": self.detail}


class Notifier:
    name = "notifier"

    def send(self, report: Report) -> Delivery:
        raise NotImplementedError


class NotifyError(Exception):
    """Carries a message that is safe to log: it never contains the URL."""


def redact(text: str, env: dict[str, str]) -> str:
    """Remove webhook URLs (and their secret path) from ``text``."""
    for name in SECRET_ENV_VARS:
        secret = env.get(name, "").strip()
        if not secret:
            continue
        text = text.replace(secret, "[redacted]")
        path = urlsplit(secret).path.strip("/")
        if len(path) >= 8:
            text = text.replace(path, "[redacted]")
    return text


def webhook_url(env: dict[str, str], name: str) -> str:
    """The webhook URL from the environment, validated; never from disk."""
    url = env.get(name, "").strip()
    if not url:
        raise NotifyError(f"{name} is not set; report not sent")
    scheme = urlsplit(url).scheme.lower()
    if scheme not in ("https", "http"):
        raise NotifyError(f"{name} must be an http(s) URL; report not sent")
    return url


def post_json(url: str, payload: dict, clock: Clock, retries: int = 2) -> int:
    """POST ``payload`` as JSON and return the HTTP status.

    Retries on rate limiting (429, honouring Retry-After) and on connection
    errors. Raises :class:`NotifyError` with a URL-free message on failure.
    """
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_error = "request failed"
    for attempt in range(retries + 1):
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                response.read()
                return response.status
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            exc.close()
            if exc.code == 429 and attempt < retries:
                clock.real_sleep(_retry_wait(retry_after))
                continue
            if exc.code >= 500 and attempt < retries:
                clock.real_sleep(0.5 * (attempt + 1))
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            last_error = f"connection failed ({type(reason).__name__})"
            if attempt < retries:
                clock.real_sleep(0.5 * (attempt + 1))
                continue
            break
    raise NotifyError(last_error)


def _retry_wait(header: str | None) -> float:
    try:
        return min(max(float(header), 0.0), MAX_RETRY_WAIT) if header else 1.0
    except ValueError:
        return 1.0
