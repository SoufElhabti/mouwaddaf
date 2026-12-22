"""Small builders shared by several test modules."""

from __future__ import annotations

from datetime import datetime

from mouwaddaf.plan import Plan, new_plan
from mouwaddaf.report import Report, build_report

BRANCH = "mouwaddaf/add-login"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def sample_plan(done: int = 1, total: int = 3) -> Plan:
    slots = [datetime(2026, 1, 5, 9), datetime(2026, 1, 5, 13, 30), datetime(2026, 1, 5, 17, 15)]
    slots += [datetime(2026, 1, 6, 9 + n) for n in range(total - 3)]
    plan = new_plan(
        "Add login to the app",
        "add-login",
        BRANCH,
        "main",
        "a" * 40,
        datetime(2026, 1, 5, 8, 50),
        [{"title": f"Step {n} title", "description": f"Do step {n}."} for n in range(1, total + 1)],
        slots[:total],
    )
    for chunk in plan.chunks[:done]:
        chunk.status = "done"
    return plan


def sample_entry(**overrides) -> dict:
    entry = {
        "seq": 2,
        "kind": "session",
        "slug": "add-login",
        "session": 1,
        "chunk_id": 1,
        "chunk_title": "Step 1 title",
        "status": "done",
        "started_at": "2026-01-05T09:00:00",
        "ended_at": "2026-01-05T09:12:00",
        "agent_seconds": 700.0,
        "summary": "Added the login form and its validation.",
        "next": "Connect the form to the server.",
        "manager_summary": "The sign-in screen now exists. Next we connect it to the accounts.",
        "question": "",
        "commit": COMMIT,
        "files": [{"status": "A", "path": "app/login.py"}, {"status": "M", "path": "app/routes.py"}],
        "error": "",
        "done_after": 1,
    }
    entry.update(overrides)
    return entry


def sample_report(language: str = "en", plan: Plan | None = None, **overrides) -> Report:
    return build_report(plan or sample_plan(), sample_entry(**overrides), language)


class ScriptedBackend:
    """A backend whose working sessions are scripted step by step.

    Each step is either a callable ``(request) -> str`` or an exception to
    raise. ``steps`` are consumed by working sessions, ``plan_steps`` by
    planning requests. Every request is recorded. When a script runs out,
    ``fallback`` (usually a MockBackend) takes over.
    """

    name = "scripted"

    def __init__(self, steps=(), fallback=None, plan_steps=()):
        self.steps = list(steps)
        self.plan_steps = list(plan_steps)
        self.fallback = fallback
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        script = self.plan_steps if request.mode == "plan" else self.steps
        if script:
            step = script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step(request)
        if self.fallback is None:
            raise AssertionError("ScriptedBackend ran out of steps")
        return self.fallback.run(request)

    def prompts(self, mode: str) -> list[str]:
        return [request.prompt for request in self.requests if request.mode == mode]


def done_reply(summary: str = "Did the work.", **extra) -> str:
    import json

    body = {"status": "done", "summary": summary, "manager_summary": "It is done. All is well."}
    body.update(extra)
    return "```json\n" + json.dumps(body) + "\n```"
