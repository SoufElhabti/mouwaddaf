"""The plan: a task split into 3-8 chunks, one per session.

Two things are validated strictly here:

* what the agent sends back when asked to split a task (``parse_agent_plan``),
* what is stored in ``.mouwaddaf/plan.json`` (``Plan.from_dict``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import BRANCH_PREFIX
from .errors import PlanError

MIN_CHUNKS = 3
MAX_CHUNKS = 8
MAX_TITLE = 120
MAX_DESCRIPTION = 2000
PLAN_VERSION = 1

PENDING = "pending"
DONE = "done"
BLOCKED = "blocked"
STATUSES = (PENDING, DONE, BLOCKED)

_FENCE = re.compile(r"\A```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\Z", re.S)


def slugify(task: str, max_length: int = 40) -> str:
    """A short ASCII branch-safe slug for a task description."""
    normalized = unicodedata.normalize("NFKD", task)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rsplit("-", 1)[0].strip("-") or slug[:max_length].strip("-")
    if not slug:
        slug = "task-" + hashlib.sha1(task.encode("utf-8")).hexdigest()[:8]
    return slug


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise PlanError(f"plan JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str):
    raise PlanError(f"plan JSON contains {name}, which is not valid JSON")


def parse_agent_plan(text: str) -> list[dict[str, str]]:
    """Validate the planner's reply and return ``[{title, description}, ...]``.

    The reply must be exactly one JSON object, optionally wrapped in a single
    Markdown code fence, of the form ``{"chunks": [{"title": ..., "description": ...}]}``
    with 3 to 8 chunks. Anything else raises :class:`PlanError` with a message
    precise enough to send back to the agent.
    """
    if not isinstance(text, str) or not text.strip():
        raise PlanError("the planner returned an empty reply")
    body = text.strip()
    fenced = _FENCE.match(body)
    if fenced:
        body = fenced.group(1).strip()
    try:
        data = json.loads(
            body,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise PlanError(
            f"the reply is not a single JSON object ({exc.msg} at line {exc.lineno})"
        ) from exc

    if not isinstance(data, dict):
        raise PlanError("the top level of the plan must be a JSON object")
    if set(data) != {"chunks"}:
        extra = sorted(set(data) - {"chunks"})
        if "chunks" not in data:
            raise PlanError('the plan object must have exactly one key: "chunks"')
        raise PlanError(f"unexpected top-level key(s): {', '.join(extra)}")
    chunks = data["chunks"]
    if not isinstance(chunks, list):
        raise PlanError('"chunks" must be a JSON array')
    if not MIN_CHUNKS <= len(chunks) <= MAX_CHUNKS:
        raise PlanError(
            f"expected between {MIN_CHUNKS} and {MAX_CHUNKS} chunks, got {len(chunks)}"
        )

    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for number, chunk in enumerate(chunks, start=1):
        where = f"chunk {number}"
        if not isinstance(chunk, dict):
            raise PlanError(f"{where}: must be a JSON object")
        if set(chunk) != {"title", "description"}:
            missing = sorted({"title", "description"} - set(chunk))
            extra = sorted(set(chunk) - {"title", "description"})
            detail = []
            if missing:
                detail.append("missing " + ", ".join(missing))
            if extra:
                detail.append("unexpected " + ", ".join(extra))
            raise PlanError(
                f'{where}: must have exactly the keys "title" and "description" '
                f"({'; '.join(detail)})"
            )
        title, description = chunk["title"], chunk["description"]
        if not isinstance(title, str) or not title.strip():
            raise PlanError(f"{where}: title must be a non-empty string")
        if not isinstance(description, str) or not description.strip():
            raise PlanError(f"{where}: description must be a non-empty string")
        title = " ".join(title.split())
        description = description.strip()
        if len(title) > MAX_TITLE:
            raise PlanError(f"{where}: title is longer than {MAX_TITLE} characters")
        if len(description) > MAX_DESCRIPTION:
            raise PlanError(f"{where}: description is longer than {MAX_DESCRIPTION} characters")
        if title.casefold() in seen:
            raise PlanError(f"{where}: duplicate title {title!r}")
        seen.add(title.casefold())
        result.append({"title": title, "description": description})
    return result


@dataclass
class Chunk:
    id: int
    title: str
    description: str
    status: str = PENDING
    scheduled_at: datetime | None = None
    attempts: int = 0
    commit: str | None = None
    completed_at: datetime | None = None
    question: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "status": self.status,
            "scheduled_at": _iso(self.scheduled_at),
            "attempts": self.attempts,
            "commit": self.commit,
            "completed_at": _iso(self.completed_at),
            "question": self.question,
        }


@dataclass
class Plan:
    task: str
    slug: str
    branch: str
    base_branch: str
    base_commit: str
    created_at: datetime
    chunks: list[Chunk] = field(default_factory=list)
    version: int = PLAN_VERSION

    # ---- queries

    @property
    def total(self) -> int:
        return len(self.chunks)

    @property
    def done_count(self) -> int:
        return sum(1 for chunk in self.chunks if chunk.status == DONE)

    @property
    def complete(self) -> bool:
        return all(chunk.status == DONE for chunk in self.chunks)

    @property
    def blocked_chunk(self) -> Chunk | None:
        return next((chunk for chunk in self.chunks if chunk.status == BLOCKED), None)

    @property
    def next_chunk(self) -> Chunk | None:
        """The chunk the next session works on (chunks run strictly in order)."""
        return next((chunk for chunk in self.chunks if chunk.status != DONE), None)

    def chunk(self, chunk_id: int) -> Chunk:
        for chunk in self.chunks:
            if chunk.id == chunk_id:
                return chunk
        raise PlanError(f"no chunk with id {chunk_id}")

    # ---- (de)serialisation

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "task": self.task,
            "slug": self.slug,
            "branch": self.branch,
            "base_branch": self.base_branch,
            "base_commit": self.base_commit,
            "created_at": _iso(self.created_at),
            "chunks": [chunk.to_dict() for chunk in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: object) -> "Plan":
        if not isinstance(data, dict):
            raise PlanError("plan.json: the top level must be an object")
        for key in ("task", "slug", "branch", "base_branch", "base_commit", "created_at", "chunks"):
            if key not in data:
                raise PlanError(f"plan.json: missing key {key!r}")
        if data.get("version", PLAN_VERSION) != PLAN_VERSION:
            raise PlanError(f"plan.json: unsupported version {data.get('version')!r}")
        branch = data["branch"]
        if not isinstance(branch, str) or not branch.startswith(BRANCH_PREFIX):
            raise PlanError(f"plan.json: branch must start with {BRANCH_PREFIX!r}")
        if not isinstance(data["chunks"], list) or not data["chunks"]:
            raise PlanError("plan.json: chunks must be a non-empty list")
        chunks: list[Chunk] = []
        for position, raw in enumerate(data["chunks"], start=1):
            if not isinstance(raw, dict):
                raise PlanError(f"plan.json: chunk {position} must be an object")
            status = raw.get("status", PENDING)
            if status not in STATUSES:
                raise PlanError(f"plan.json: chunk {position} has unknown status {status!r}")
            if raw.get("id") != position:
                raise PlanError(f"plan.json: chunk {position} must have id {position}")
            for key in ("title", "description"):
                if not isinstance(raw.get(key), str) or not raw[key].strip():
                    raise PlanError(f"plan.json: chunk {position} needs a non-empty {key}")
            chunks.append(
                Chunk(
                    id=position,
                    title=raw["title"],
                    description=raw["description"],
                    status=status,
                    scheduled_at=_parse_dt(raw.get("scheduled_at")),
                    attempts=int(raw.get("attempts", 0)),
                    commit=raw.get("commit"),
                    completed_at=_parse_dt(raw.get("completed_at")),
                    question=raw.get("question"),
                )
            )
        return cls(
            task=str(data["task"]),
            slug=str(data["slug"]),
            branch=branch,
            base_branch=str(data["base_branch"]),
            base_commit=str(data["base_commit"]),
            created_at=_parse_dt(data["created_at"]) or datetime(1970, 1, 1),
            chunks=chunks,
        )


def new_plan(
    task: str,
    slug: str,
    branch: str,
    base_branch: str,
    base_commit: str,
    created_at: datetime,
    chunks: list[dict[str, str]],
    slots: list[datetime],
) -> Plan:
    if len(chunks) != len(slots):
        raise PlanError("internal error: one schedule slot is needed per chunk")
    return Plan(
        task=task,
        slug=slug,
        branch=branch,
        base_branch=base_branch,
        base_commit=base_commit,
        created_at=created_at,
        chunks=[
            Chunk(
                id=number,
                title=chunk["title"],
                description=chunk["description"],
                scheduled_at=slot,
            )
            for number, (chunk, slot) in enumerate(zip(chunks, slots), start=1)
        ],
    )


def load_plan(path: Path) -> Plan | None:
    """The stored plan, or ``None`` when no task has been started yet."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    if not text.strip():
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanError(f"plan.json is not valid JSON: {exc}") from exc
    if data == {}:
        return None
    return Plan.from_dict(data)


def save_plan(path: Path, plan: Plan) -> None:
    """Write atomically, so a crash never leaves half a plan behind."""
    write_atomic(path, json.dumps(plan.to_dict(), indent=2, ensure_ascii=False) + "\n")


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value is not None else None


def _parse_dt(value: object) -> datetime | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise PlanError(f"plan.json: expected an ISO datetime, got {value!r}")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise PlanError(f"plan.json: {value!r} is not an ISO datetime") from exc
