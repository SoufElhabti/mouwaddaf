"""Notifiers that stay on this machine: the console and a Markdown file."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TextIO

from ..report import Report
from .base import Delivery, Notifier


class ConsoleNotifier(Notifier):
    name = "console"

    def __init__(self, stream: TextIO | None = None):
        self._stream = stream

    def send(self, report: Report) -> Delivery:
        stream = self._stream or sys.stdout
        stream.write("\n" + report.render_text() + "\n\n")
        stream.flush()
        return Delivery(self.name, True, "printed")


def file_text(report: Report) -> str:
    """One Markdown section per report, appended to the reports file."""
    lines = [
        f"## {report.headline}",
        "",
        *[f"- {line}" for line in report.meta_lines],
        "",
        f"### {report.heading('a')}",
        "",
        *report.done_lines(code=lambda text: f"`{text}`"),
        "",
        f"### {report.heading('b')}",
        "",
        *report.next_lines(),
        "",
        f"### {report.heading('c')}",
        "",
        report.manager_text,
        "",
        "---",
        "",
    ]
    return "\n".join(lines)


class FileNotifier(Notifier):
    name = "file"

    def __init__(self, path: Path):
        self.path = Path(path)

    def send(self, report: Report) -> Delivery:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(file_text(report))
        except OSError as exc:
            return Delivery(self.name, False, f"could not write the report file ({exc.strerror})")
        return Delivery(self.name, True, self.path.name)
