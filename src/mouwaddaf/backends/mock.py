"""A deterministic, offline stand-in for an agent. Used by tests and the demo.

Planning: returns ``chunks`` chunks with fixed titles.

Working on chunk N: creates ``mouwaddaf_mock/chunk-NN.md`` and appends one line
to ``WORKLOG.md``, so every session adds one file and modifies another. Given
the same prompt and the same directory contents it always does the same thing.

If N is listed in ``block_on`` and the developer has not answered yet, it
changes nothing and asks a question instead.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..clock import Clock
from ..config import MockConfig
from ..i18n import t
from ..prompts import parse_header
from .base import PLAN, Backend, Request

MOCK_DIR = "mouwaddaf_mock"
LOG_FILE = "WORKLOG.md"

STEP_TITLES = (
    "Set up the groundwork",
    "Build the core piece",
    "Cover the edge cases",
    "Add the tests",
    "Wire everything together",
    "Polish the rough edges",
    "Write the documentation",
    "Final check and cleanup",
)


class MockBackend(Backend):
    name = "mock"

    def __init__(self, cfg: MockConfig, clock: Clock):
        self.cfg = cfg
        self.clock = clock

    def run(self, request: Request) -> str:
        info = parse_header(request.prompt)
        if request.mode == PLAN:
            return self._plan(info)
        self.clock.real_sleep(self.cfg.work_seconds)
        return self._work(info, Path(request.cwd))

    def _plan(self, info: dict) -> str:
        task = " ".join(str(info["task"]).split())
        count = self.cfg.chunks
        chunks = [
            {
                "title": title,
                "description": f"{title} for the task \"{task}\" (mock step {number} of {count}).",
            }
            for number, title in enumerate(STEP_TITLES[:count], start=1)
        ]
        return json.dumps({"chunks": chunks}, indent=2)

    def _work(self, info: dict, cwd: Path) -> str:
        number, total = int(info["chunk_id"]), int(info["total_chunks"])
        title, language = str(info["chunk_title"]), str(info.get("language", "en"))
        facts = dict(number=number, total=total, title=title)

        if number in self.cfg.block_on and not info.get("answer"):
            return _reply(
                status="blocked",
                summary=t("mock.blocked_summary", language, **facts),
                next="",
                question=t("mock.question", language, **facts),
                manager_summary="",
            )

        new_file = f"{MOCK_DIR}/chunk-{number:02d}.md"
        target = cwd / new_file
        target.parent.mkdir(parents=True, exist_ok=True)
        body = f"# Step {number} of {total}: {title}\n\nTask: {info['task']}\n"
        if info.get("answer"):
            body += f"\nDeveloper's answer taken into account: {info['answer']}\n"
        target.write_text(body, encoding="utf-8")

        log = cwd / LOG_FILE
        previous = log.read_text(encoding="utf-8") if log.exists() else "# Work log\n\n"
        log.write_text(previous + f"- step {number}/{total}: {title}\n", encoding="utf-8")

        return _reply(
            status="done",
            summary=t("mock.summary", language, new_file=new_file, log_file=LOG_FILE, **facts),
            next=t("mock.next_last" if number == total else "mock.next", language),
            question="",
            manager_summary=t("mock.manager", language, **facts),
        )


def _reply(**fields: str) -> str:
    return (
        "Mock agent: session finished.\n\n```json\n"
        + json.dumps(fields, ensure_ascii=False, indent=2)
        + "\n```\n"
    )
