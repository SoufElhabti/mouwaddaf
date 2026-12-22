"""Prompts, and the cold start.

A session knows nothing but three files: ``task.md``, ``plan.json`` and
``journal.jsonl``. :func:`read_context` reads exactly those, from disk, every
time, and :func:`work_prompt` is a pure function of what it returns. No state
is carried from one session to the next in memory, and agent backends are
invoked without any conversation-resume option.

Each prompt starts with a small machine-readable header so that the ``mock``
backend (and any wrapper script used with the ``command`` backend) can tell
what is being asked without parsing prose.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import JOURNAL_FILE, PLAN_FILE, TASK_FILE
from .errors import MouwaddafError
from .i18n import LANGUAGE_NAMES
from .journal import Journal
from .plan import DONE, MAX_CHUNKS, MIN_CHUNKS, Chunk, Plan, load_plan

HEADER_OPEN = "<mouwaddaf-session>"
HEADER_CLOSE = "</mouwaddaf-session>"
MAX_JOURNAL_ENTRIES = 60
CONTEXT_FILES = (TASK_FILE, PLAN_FILE, JOURNAL_FILE)


@dataclass(frozen=True)
class Context:
    """Everything a session is allowed to know."""

    task: str
    plan: Plan
    journal: tuple[dict, ...]


def read_context(state_dir: Path) -> Context:
    """Read the task, the plan and the journal: the whole memory of a session."""
    task_path = state_dir / TASK_FILE
    try:
        task = task_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise MouwaddafError(f"{task_path} is missing. Run `mouwaddaf init`.") from exc
    plan = load_plan(state_dir / PLAN_FILE)
    if plan is None:
        raise MouwaddafError('no task yet. Run `mouwaddaf start "<task>"` first.')
    entries = Journal(state_dir / JOURNAL_FILE).read(slug=plan.slug)
    return Context(task=task or plan.task, plan=plan, journal=tuple(entries))


def header(data: dict) -> str:
    return f"{HEADER_OPEN}\n{json.dumps(data, ensure_ascii=False)}\n{HEADER_CLOSE}"


def parse_header(prompt: str) -> dict:
    """The machine-readable header of a prompt (used by the mock backend)."""
    start = prompt.find(HEADER_OPEN)
    end = prompt.find(HEADER_CLOSE)
    if start < 0 or end < 0 or end < start:
        raise ValueError("prompt has no mouwaddaf session header")
    return json.loads(prompt[start + len(HEADER_OPEN) : end])


# --------------------------------------------------------------------------
# planning


def plan_prompt(task: str, session_minutes: int, language: str, error: str | None = None) -> str:
    head = header(
        {
            "mode": "plan",
            "task": task,
            "min_chunks": MIN_CHUNKS,
            "max_chunks": MAX_CHUNKS,
            "language": language,
        }
    )
    retry = ""
    if error:
        retry = (
            "\n\nYour previous reply was rejected: "
            f"{error}\nReply again with only the JSON object, exactly as specified.\n"
        )
    return f"""{head}

You are planning a software task for a developer. The work will be done later,
one small chunk per working session, by an agent that starts each session with
no memory except the task, this plan and a journal of earlier sessions.

# Task

{task}

# What to do

Look at the repository in the current directory if that helps you plan. Do not
change any file. Split the task into between {MIN_CHUNKS} and {MAX_CHUNKS} small chunks such that:

- each chunk fits comfortably in one focused session of about {session_minutes} minutes;
- chunks are done strictly in order and each one builds on the previous ones;
- every chunk leaves the repository in a working state;
- together the chunks complete the task, including tests where they make sense.

# Reply format (strict)

Reply with one JSON object and nothing else: no prose before or after it.

{{"chunks": [{{"title": "...", "description": "..."}}]}}

- "title": a short plain-language name for the chunk (at most 80 characters).
- "description": concrete instructions for the session that will do the chunk,
  including how to check that it worked.
- No other keys. Between {MIN_CHUNKS} and {MAX_CHUNKS} chunks. Every title must be different.
- Write titles and descriptions in {LANGUAGE_NAMES.get(language, "English")}.{retry}"""


# --------------------------------------------------------------------------
# working sessions


def latest_answer(journal: tuple[dict, ...], chunk_id: int) -> str | None:
    """The developer's most recent answer about this chunk, if any."""
    for entry in reversed(journal):
        if entry.get("kind") == "answer" and entry.get("chunk_id") == chunk_id:
            return entry.get("text")
    return None


def session_number(journal: tuple[dict, ...]) -> int:
    return sum(1 for entry in journal if entry.get("kind") == "session") + 1


def _plan_lines(plan: Plan, current: Chunk) -> str:
    lines = []
    for chunk in plan.chunks:
        if chunk.id == current.id:
            mark = "THIS SESSION"
        elif chunk.status == DONE:
            mark = "done"
        else:
            mark = "later"
        lines.append(f"{chunk.id}. [{mark}] {chunk.title}\n   {chunk.description}")
    return "\n".join(lines)


def _journal_lines(journal: tuple[dict, ...]) -> str:
    lines = []
    relevant = [entry for entry in journal if entry.get("kind") in ("session", "answer")]
    skipped = max(0, len(relevant) - MAX_JOURNAL_ENTRIES)
    if skipped:
        lines.append(f"({skipped} older entries not shown)")
    for entry in relevant[-MAX_JOURNAL_ENTRIES:]:
        when = _short_when(entry.get("at"))
        if entry["kind"] == "answer":
            lines.append(
                f"- {when}: the developer answered about chunk {entry.get('chunk_id')}: "
                f"{entry.get('text')}"
            )
            continue
        line = (
            f"- {when}: session {entry.get('session')}, chunk {entry.get('chunk_id')} "
            f"\"{entry.get('chunk_title')}\": {entry.get('status')}."
        )
        if entry.get("summary"):
            line += f" {entry['summary']}"
        if entry.get("commit"):
            files = ", ".join(item["path"] for item in entry.get("files", [])[:15])
            line += f" (commit {entry['commit'][:7]}; files: {files})"
        if entry.get("question"):
            line += f" Question asked: {entry['question']}"
        if entry.get("error"):
            line += f" Problem: {entry['error']}"
        lines.append(line)
    return "\n".join(lines) if lines else "(empty: this is the first session)"


def _short_when(value: str | None) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%a %d %b %H:%M")
    except (TypeError, ValueError):
        return "?"


def work_prompt(context: Context, language: str) -> str:
    """The prompt for the next session. Depends on ``context`` and nothing else."""
    plan = context.plan
    chunk = plan.next_chunk
    if chunk is None:
        raise MouwaddafError("every chunk is already done")
    answer = latest_answer(context.journal, chunk.id)
    number = session_number(context.journal)
    head = header(
        {
            "mode": "work",
            "session": number,
            "chunk_id": chunk.id,
            "chunk_title": chunk.title,
            "total_chunks": plan.total,
            "task": plan.task,
            "language": language,
            "answer": answer,
        }
    )
    answer_block = ""
    if answer:
        answer_block = (
            "\nYou asked the developer a question about this chunk in an earlier "
            f"session. Their answer:\n\n> {answer}\n\nUse it, and continue the chunk.\n"
        )
    language_name = LANGUAGE_NAMES.get(language, "English")
    return f"""{head}

You are working on a software task the way a careful employee would: in short,
spaced sessions, one small chunk at a time. This is session {number}.

You are starting cold. You have no memory of earlier sessions. Everything you
know is in the three documents below (the task, the plan and the journal) and
in the repository in your current directory.

# Task

{context.task}

# Plan

{_plan_lines(plan, chunk)}

# Journal (earlier sessions, oldest first)

{_journal_lines(context.journal)}

# Your job in this session

Do exactly one chunk: chunk {chunk.id} of {plan.total}, "{chunk.title}".

{chunk.description}
{answer_block}
Rules:

- Do only this chunk. Do not start later chunks, even if you finish early.
- Work only inside the current directory. Do not switch branches, do not push,
  and do not create commits: your changes are committed for you when the
  session ends.
- Check your work (run the relevant tests or commands) before you finish.
- If you cannot proceed without a decision or information that only the
  developer has, stop and ask one clear question instead of guessing.

# How to finish

End your reply with one JSON object in a ```json code fence, and nothing after it:

```json
{{"status": "done", "summary": "...", "next": "...", "question": "", "manager_summary": "..."}}
```

- "status": "done" when the chunk is complete, "blocked" when you need an
  answer from the developer first.
- "summary": what you actually did in THIS session, in 1 to 4 sentences. Facts
  only. Never describe work from earlier sessions or work you did not do.
- "next": one sentence on what should happen next.
- "question": only when status is "blocked": the single question you need
  answered. Otherwise an empty string.
- "manager_summary": 2 or 3 plain sentences for a non-technical manager about
  this session. No jargon, no file names, no code, no acronyms.
- Write "summary", "next", "question" and "manager_summary" in {language_name}.
"""
