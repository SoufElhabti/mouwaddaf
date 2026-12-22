"""The journal: ``.mouwaddaf/journal.jsonl``, one JSON object per line.

It is append-only by construction: this module can add a line and read lines,
and offers nothing that rewrites or removes one. Every entry carries a
sequence number, so a missing or reordered line is detectable (``verify``).

Entry kinds
-----------
``plan``     a task was split into chunks
``session``  one working session (status ``done``, ``blocked`` or ``failed``)
``answer``   the developer answered a question
``report``   a report was handed to the notifiers (delivery result per notifier)
``abandon``  an unfinished task was replaced by a new one
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .errors import MouwaddafError

KINDS = ("plan", "session", "answer", "report", "abandon")


class JournalError(MouwaddafError):
    pass


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self, slug: str | None = None, kind: str | None = None) -> list[dict]:
        """All entries in order, optionally filtered by task slug and kind."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        entries: list[dict] = []
        for line_number, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                raise JournalError(
                    f"{self.path.name} line {line_number} is not valid JSON: {exc.msg}"
                ) from exc
            if not isinstance(entry, dict):
                raise JournalError(f"{self.path.name} line {line_number} is not an object")
            entries.append(entry)
        if slug is not None:
            entries = [entry for entry in entries if entry.get("slug") == slug]
        if kind is not None:
            entries = [entry for entry in entries if entry.get("kind") == kind]
        return entries

    def append(self, kind: str, when: datetime, slug: str, **fields) -> dict:
        """Add one entry at the end of the journal and return it."""
        if kind not in KINDS:
            raise JournalError(f"unknown journal entry kind {kind!r}")
        existing = self.read()
        entry = {
            "seq": (existing[-1].get("seq", len(existing)) + 1) if existing else 1,
            "at": when.isoformat(timespec="seconds"),
            "kind": kind,
            "slug": slug,
            **fields,
        }
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        if "\n" in line:
            raise JournalError("internal error: a journal entry must be a single line")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if self.path.exists() and self.path.stat().st_size > 0:
            with open(self.path, "rb") as handle:
                handle.seek(-1, os.SEEK_END)
                needs_newline = handle.read(1) != b"\n"
        with open(self.path, "a", encoding="utf-8") as handle:
            if needs_newline:
                handle.write("\n")
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return entry

    def verify(self) -> None:
        """Raise if sequence numbers are not 1, 2, 3, ... (a line was lost or moved)."""
        for expected, entry in enumerate(self.read(), start=1):
            if entry.get("seq") != expected:
                raise JournalError(
                    f"journal is not intact: entry {expected} has seq {entry.get('seq')!r}"
                )

    def sessions(self, slug: str) -> list[dict]:
        return self.read(slug=slug, kind="session")
