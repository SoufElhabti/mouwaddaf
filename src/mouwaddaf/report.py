"""Reports: what the developer (and their manager) reads after each session.

Every report has the same three parts:

(a) what was done this session, with the commit hash and files touched;
(b) what's next, plus any question for the developer;
(c) "For your N+1": 2-3 plain sentences, ready to forward.

A report is built from exactly one journal session entry plus the plan. The
commit hash and file list in that entry come from git, not from what the agent
says, so a report cannot claim work that did not happen in that session.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .i18n import format_when, t
from .plan import Plan

MAX_FILES_LISTED = 20

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
_JARGON = (
    re.compile(
        r"[\w./-]+\.(?:py|js|jsx|ts|tsx|json|toml|md|ya?ml|go|rs|java|rb|php|c|cc|cpp|h|"
        r"sh|html|css|sql|lock|txt|cfg|ini)\b",
        re.I,
    ),
    re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"),  # commit hashes
    re.compile(r"\w\(\)|::|=>|->|[{}<>]|https?://"),
    re.compile(r"\b[a-z0-9]+_[a-z0-9_]+\b"),  # snake_case identifiers
    re.compile(r"(?:^|\s)/[\w/-]+"),  # paths and routes
)


@dataclass(frozen=True)
class Report:
    kind: str  # progress | final | question | failure
    language: str
    task: str
    branch: str
    session: int
    chunk_id: int
    chunk_title: str
    total: int
    done: int
    at: datetime
    done_text: str
    commit: str | None
    files: tuple[tuple[str, str], ...]  # (status letter, path)
    next_text: str
    next_line: str
    question: str | None
    manager_text: str

    # ---- the pieces every renderer shares

    @property
    def title(self) -> str:
        return t(f"title.{self.kind}", self.language)

    @property
    def when(self) -> str:
        return format_when(self.at, self.language)

    @property
    def headline(self) -> str:
        return f"mouwaddaf · {self.title} · {self.when}"

    @property
    def meta_lines(self) -> list[str]:
        lang = self.language
        return [
            f"{t('label.task', lang)}: {self.task}",
            f"{t('label.session', lang)} {self.session} · {t('label.chunk', lang)} "
            f"{self.chunk_id}/{self.total}: {self.chunk_title}",
            f"{t('label.progress', lang)}: "
            f"{t('progress.value', lang, done=self.done, total=self.total)}",
        ]

    @property
    def short_commit(self) -> str | None:
        return self.commit[:7] if self.commit else None

    def heading(self, part: str) -> str:
        key = {"a": "section.done", "b": "section.next", "c": "section.manager"}[part]
        return f"({part}) {t(key, self.language)}"

    def done_lines(self, code=lambda text: text) -> list[str]:
        lang = self.language
        lines = [self.done_text]
        if self.commit:
            lines.append(
                f"{t('label.commit', lang)}: {code(self.short_commit)} "
                f"({t('label.branch', lang)} {code(self.branch)})"
            )
            lines.append(f"{t('label.files', lang)}:")
            for status, path in self.files[:MAX_FILES_LISTED]:
                key = f"file.{status}" if status in "AMD" and status else "file.other"
                lines.append(f"  - {code(path)} ({t(key, lang)})")
            if len(self.files) > MAX_FILES_LISTED:
                lines.append(
                    "  " + t("more_files", lang, count=len(self.files) - MAX_FILES_LISTED)
                )
        elif self.kind != "failure":
            lines.append(t("no_commit", lang))
        return lines

    def next_lines(self) -> list[str]:
        lang = self.language
        lines = []
        if self.next_text:
            lines.append(self.next_text)
        lines.append(self.next_line)
        if self.question:
            lines.append(f"{t('question.label', lang)}: {self.question}")
            lines.append(t("question.howto", lang))
        else:
            lines.append(t("question.none", lang))
        return lines

    def render_text(self) -> str:
        """Plain text, used by the console and file notifiers."""
        parts = [
            f"== {self.headline} ==",
            *self.meta_lines,
            "",
            self.heading("a"),
            *self.done_lines(),
            "",
            self.heading("b"),
            *self.next_lines(),
            "",
            self.heading("c"),
            self.manager_text,
        ]
        return "\n".join(parts)


# --------------------------------------------------------------------------
# the forward-ready paragraph


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_END.split(text.strip()) if part.strip()]


def looks_jargony(text: str) -> bool:
    return any(pattern.search(text) for pattern in _JARGON)


def manager_paragraph(agent_text: str | None, fallback: list[str]) -> str:
    """2-3 plain sentences for a manager.

    The agent's own wording is used when it is usable. It is replaced by plain
    factual sentences when it is missing or reads like jargon, trimmed when it
    runs past three sentences, and topped up when it is a single sentence.
    """
    if len(fallback) < 2:
        raise ValueError("the fallback must provide at least two sentences")
    cleaned = " ".join((agent_text or "").replace("`", "").split())
    if not cleaned or looks_jargony(cleaned):
        return " ".join(fallback[:3])
    sentences = split_sentences(cleaned)
    if sentences and sentences[-1][-1] not in ".!?…":
        sentences[-1] += "."
    if len(sentences) > 3:
        sentences = sentences[:3]
    if len(sentences) < 2:
        sentences.append(fallback[1])
    return " ".join(sentences)


# --------------------------------------------------------------------------
# building a report from one session


def build_report(plan: Plan, entry: dict, language: str) -> Report:
    """The report for the session recorded in journal ``entry``."""
    lang = language
    status = entry["status"]
    chunk = plan.chunk(entry["chunk_id"])
    total = plan.total
    done = entry.get("done_after", plan.done_count)
    at = datetime.fromisoformat(entry["ended_at"])
    upcoming = plan.next_chunk
    next_when = (
        format_when(upcoming.scheduled_at, lang)
        if upcoming is not None and upcoming.scheduled_at is not None
        else None
    )
    question = entry.get("question") or None
    facts = dict(number=chunk.id, total=total, title=chunk.title)

    if upcoming is None:
        next_line = t("next.none", lang, branch=plan.branch)
    elif question:
        next_line = t("next.waiting", lang)
    else:
        next_line = t(
            "next.session",
            lang,
            when=next_when,
            number=upcoming.id,
            total=total,
            title=upcoming.title,
        )

    if status == "failed":
        kind = "question" if question else "failure"
        reason = _as_sentence(entry.get("error") or "unknown error")
        done_text = t("failure.done", lang, reason=reason)
        next_text = "" if question else t("failure.retry", lang)
        manager = manager_paragraph(
            None,
            [
                t("manager.failed", lang, **facts),
                t("manager.blocked_why", lang) if question else t("manager.failed_retry", lang),
            ],
        )
    elif status == "blocked":
        kind = "question"
        done_text = entry.get("summary") or ""
        next_text = entry.get("next") or ""
        manager = manager_paragraph(
            entry.get("manager_summary"),
            [t("manager.blocked", lang, **facts), t("manager.blocked_why", lang)],
        )
    else:
        kind = "final" if upcoming is None else "progress"
        done_text = entry.get("summary") or ""
        next_text = entry.get("next") or ""
        fallback = [
            t("manager.step_done", lang, **facts),
            t("manager.progress", lang, done=done, total=total),
        ]
        if upcoming is None:
            fallback[1] = t("manager.all_done", lang)
        elif next_when:
            fallback.append(t("manager.next", lang, when=next_when))
        manager = manager_paragraph(entry.get("manager_summary"), fallback)

    return Report(
        kind=kind,
        language=lang,
        task=plan.task,
        branch=plan.branch,
        session=entry["session"],
        chunk_id=chunk.id,
        chunk_title=chunk.title,
        total=total,
        done=done,
        at=at,
        done_text=done_text,
        commit=entry.get("commit"),
        files=tuple((item["status"], item["path"]) for item in entry.get("files", [])),
        next_text=next_text,
        next_line=next_line,
        question=question,
        manager_text=manager,
    )


def _as_sentence(text: str) -> str:
    text = " ".join(text.split())
    return text if text[-1:] in ".!?" else text + "."
