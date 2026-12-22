"""The engine: start a task, run due sessions, take answers.

One session, start to finish (``Engine.tick`` when a chunk is due):

1. read the task, plan and journal from disk (cold start);
2. make sure the ``mouwaddaf/<slug>`` worktree is clean and on its branch;
3. hand the prompt to the backend and time how long it really works;
4. fold whatever changed into exactly one commit on the work branch;
5. update the plan and append the session to the journal;
6. build the report from that journal entry and send it.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import gitops, schedule
from .backends import PLAN, WORK, Backend, Request, make_backend
from .clock import Clock, ScaledClock, SystemClock, real_epoch
from .config import (
    CONFIG_FILE,
    DIR_NAME,
    JOURNAL_FILE,
    LOCK_FILE,
    PLAN_FILE,
    STATE_FILE,
    TASK_FILE,
    WORKTREE_DIR,
    Config,
    load_config,
    parse_sim_start,
    render_config_template,
)
from .errors import BackendError, GitError, MouwaddafError, PlanError
from .i18n import t
from .journal import Journal
from .locks import FileLock
from .notifiers import SECRET_ENV_VARS, Notifier, build_notifiers, redact, send_report
from .plan import (
    BLOCKED,
    DONE,
    PENDING,
    Plan,
    load_plan,
    new_plan,
    parse_agent_plan,
    save_plan,
    slugify,
    write_atomic,
)
from .prompts import plan_prompt, read_context, session_number, work_prompt
from .report import build_report
from .result import SessionResult, parse_session_result

PLAN_ATTEMPTS = 3
PLAN_TIMEOUT = 15 * 60  # real seconds
IDLE_POLL = 300  # workday seconds between looks at the plan while waiting
BLOCKED_POLL = 60
WRAP_UP = 60  # workday seconds of each session reserved for commit + report
TASK_PLACEHOLDER = "<!-- The task is written here by `mouwaddaf start \"<task>\"`. -->\n"
MAX_ERROR = 500

# Outcome states
NO_TASK = "no-task"
COMPLETE = "complete"
WAITING_ANSWER = "blocked"
IDLE = "idle"
BUSY = "busy"
SESSION = "session"


@dataclass(frozen=True)
class Outcome:
    """What one ``tick`` did (or why it did nothing)."""

    state: str
    message: str
    next_at: datetime | None = None
    entry: dict | None = None


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def state_dir(self) -> Path:
        return self.root / DIR_NAME

    @property
    def config(self) -> Path:
        return self.state_dir / CONFIG_FILE

    @property
    def task(self) -> Path:
        return self.state_dir / TASK_FILE

    @property
    def plan(self) -> Path:
        return self.state_dir / PLAN_FILE

    @property
    def journal(self) -> Path:
        return self.state_dir / JOURNAL_FILE

    @property
    def state(self) -> Path:
        return self.state_dir / STATE_FILE

    @property
    def lock(self) -> Path:
        return self.state_dir / LOCK_FILE

    @property
    def worktree(self) -> Path:
        return self.state_dir / WORKTREE_DIR


# --------------------------------------------------------------------------
# init and clock resolution (no Engine needed)


def init_project(
    cwd: Path,
    backend: str = "claude",
    language: str = "en",
    notifiers: tuple[str, ...] = ("console", "file"),
    force: bool = False,
) -> Paths:
    """Create ``.mouwaddaf/`` in the git repository containing ``cwd``."""
    paths = Paths(gitops.repo_root(cwd))
    if paths.config.exists() and not force:
        raise MouwaddafError(
            f"{paths.state_dir} already exists. Use `mouwaddaf init --force` to rewrite "
            "config.toml (the task, plan and journal are kept)."
        )
    paths.state_dir.mkdir(exist_ok=True)
    paths.config.write_text(
        render_config_template(backend=backend, language=language, notifiers=notifiers),
        encoding="utf-8",
    )
    load_config(paths.config)  # the template must always parse
    if not paths.task.exists():
        paths.task.write_text(TASK_PLACEHOLDER, encoding="utf-8")
    if not paths.plan.exists():
        paths.plan.write_text("{}\n", encoding="utf-8")
    if not paths.journal.exists():
        paths.journal.touch()
    gitops.exclude_state_dir(paths.root)
    return paths


def resolve_clock(cfg: Config, state_path: Path) -> Clock:
    """The real clock, or the simulated one described by ``[time]``.

    The simulated clock's anchor lives in ``state.json`` so that every
    ``mouwaddaf`` process (``run``, ``tick``, ``status``...) tells the same time.
    """
    scale, sim_start = cfg.time.time_scale, cfg.time.sim_start
    if scale == 1.0 and not sim_start:
        return SystemClock()
    state = _read_state(state_path)
    anchor = state.get("clock")
    real_now = real_epoch()
    if (
        isinstance(anchor, dict)
        and anchor.get("time_scale") == scale
        and anchor.get("sim_start") == sim_start
    ):
        return ScaledClock(
            scale, anchor["real_anchor"], datetime.fromisoformat(anchor["sim_anchor"])
        )
    if sim_start:
        sim_now = parse_sim_start(sim_start, SystemClock().now())
    elif isinstance(anchor, dict):
        previous = ScaledClock(
            anchor["time_scale"],
            anchor["real_anchor"],
            datetime.fromisoformat(anchor["sim_anchor"]),
        )
        sim_now = previous.now()
    else:
        sim_now = SystemClock().now()
    state["clock"] = {
        "time_scale": scale,
        "sim_start": sim_start,
        "real_anchor": real_now,
        "sim_anchor": sim_now.isoformat(timespec="seconds"),
    }
    write_atomic(state_path, json.dumps(state, indent=2) + "\n")
    return ScaledClock(scale, real_now, sim_now)


def _read_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------


class Engine:
    """Everything the CLI does after ``init``.

    ``clock``, ``env``, ``backend``, ``notifiers`` and ``out`` are injectable;
    left out, they come from the config file, the process environment and
    stdout. Nothing about the task is kept on the instance between calls: each
    operation re-reads the files it needs.
    """

    def __init__(
        self,
        cwd: Path,
        clock: Clock | None = None,
        env: dict[str, str] | None = None,
        backend: Backend | None = None,
        notifiers: list[Notifier] | None = None,
        out: TextIO | None = None,
    ):
        self.paths = Paths(gitops.repo_root(Path(cwd)))
        if not self.paths.config.exists():
            raise MouwaddafError(
                f"no {DIR_NAME}/ directory in {self.paths.root}. Run `mouwaddaf init` first."
            )
        self.env = dict(env) if env is not None else gitops.default_env()
        self._clock = clock
        self._backend = backend
        self._notifiers = notifiers
        self._out = out
        self.journal = Journal(self.paths.journal)

    # ---- collaborators, resolved fresh from the config on every use

    def config(self) -> Config:
        return load_config(self.paths.config)

    def clock(self, cfg: Config) -> Clock:
        if self._clock is None:
            self._clock = resolve_clock(cfg, self.paths.state)
        return self._clock

    def backend(self, cfg: Config) -> Backend:
        return self._backend or make_backend(cfg.backend, self.clock(cfg))

    def notifiers(self, cfg: Config) -> list[Notifier]:
        if self._notifiers is not None:
            return self._notifiers
        return build_notifiers(
            cfg.report, self.paths.state_dir, self.env, self.clock(cfg), self._out
        )

    @property
    def out(self) -> TextIO:
        return self._out or sys.stdout

    def say(self, message: str, now: datetime | None = None) -> None:
        prefix = f"[{now:%a %H:%M}] " if now is not None else ""
        self.out.write(f"{prefix}{message}\n")
        self.out.flush()

    def _redact(self, text: str) -> str:
        return redact(text, self.env)

    def _lock(self) -> FileLock:
        return FileLock(self.paths.lock)

    def load_plan(self) -> Plan | None:
        return load_plan(self.paths.plan)

    # ---- start

    def start(self, task: str | None = None, force: bool = False) -> Plan:
        """Split ``task`` into chunks and schedule one session per chunk."""
        cfg = self.config()
        clock = self.clock(cfg)
        lock = self._lock()
        if not lock.acquire():
            raise MouwaddafError("a session is running right now; try again when it ends")
        try:
            task_text = self._resolve_task(task)
            existing = self.load_plan()
            if existing is not None and not existing.complete and not force:
                raise MouwaddafError(
                    f"a task is still in progress ({existing.done_count}/{existing.total} "
                    f"chunks done on {existing.branch}). Finish it, or use "
                    "`mouwaddaf start --force` to abandon it and start this one."
                )
            base_commit = gitops.head_commit(self.paths.root)
            base_branch = gitops.current_branch(self.paths.root) or "(detached)"
            first_line = task_text.strip().splitlines()[0]
            slug, branch = gitops.unique_branch(self.paths.root, slugify(first_line))

            chunks = self._ask_for_plan(cfg, task_text)

            now = clock.now()
            if existing is not None and not existing.complete:
                self.journal.append(
                    "abandon",
                    now,
                    existing.slug,
                    done=existing.done_count,
                    total=existing.total,
                )
            slots = schedule.plan_slots(len(chunks), now, cfg.schedule)
            plan = new_plan(task_text, slug, branch, base_branch, base_commit, now, chunks, slots)
            gitops.exclude_state_dir(self.paths.root)
            gitops.ensure_worktree(self.paths.root, self.paths.worktree, branch, base_commit)
            write_atomic(self.paths.task, task_text.rstrip("\n") + "\n")
            save_plan(self.paths.plan, plan)
            self.journal.append(
                "plan",
                now,
                slug,
                task=task_text,
                branch=branch,
                base_branch=base_branch,
                base_commit=base_commit,
                backend=cfg.backend.name,
                time_scale=clock.time_scale,
                chunks=[
                    {"id": chunk.id, "title": chunk.title, "scheduled_at": _iso(chunk.scheduled_at)}
                    for chunk in plan.chunks
                ],
            )
            return plan
        finally:
            lock.release()

    def _resolve_task(self, task: str | None) -> str:
        if task is not None and task.strip():
            return task.strip()
        try:
            stored = self.paths.task.read_text(encoding="utf-8")
        except FileNotFoundError:
            stored = ""
        stored = stored.replace(TASK_PLACEHOLDER, "").strip()
        if not stored:
            raise MouwaddafError(
                'no task given. Use `mouwaddaf start "<task>"`, or write the task in '
                f"{DIR_NAME}/{TASK_FILE} and run `mouwaddaf start`."
            )
        return stored

    def _ask_for_plan(self, cfg: Config, task: str) -> list[dict[str, str]]:
        backend = self.backend(cfg)
        env = self._agent_env()
        error: str | None = None
        for _ in range(PLAN_ATTEMPTS):
            prompt = plan_prompt(task, cfg.schedule.session_minutes, cfg.report.language, error)
            reply = backend.run(
                Request(mode=PLAN, prompt=prompt, cwd=self.paths.root, timeout=PLAN_TIMEOUT, env=env)
            )
            try:
                return parse_agent_plan(reply)
            except PlanError as exc:
                error = str(exc)
        raise PlanError(
            f"the {backend.name} backend did not produce a valid plan after "
            f"{PLAN_ATTEMPTS} attempts. Last problem: {error}"
        )

    def _agent_env(self) -> dict[str, str]:
        hooks = gitops.install_push_guard(self.paths.state_dir)
        return gitops.agent_env(self.env, hooks, SECRET_ENV_VARS)

    # ---- tick

    def tick(self) -> Outcome:
        """Run one session if one is due; otherwise say why not."""
        lock = self._lock()
        if not lock.acquire():
            return Outcome(BUSY, "a session is already running")
        try:
            return self._tick_locked()
        finally:
            lock.release()

    def _tick_locked(self) -> Outcome:
        cfg = self.config()
        clock = self.clock(cfg)
        plan = self.load_plan()
        if plan is None:
            return Outcome(NO_TASK, 'no task yet. Run `mouwaddaf start "<task>"`.')
        if plan.complete:
            return Outcome(COMPLETE, f"task complete: all {plan.total} chunks are done")
        blocked = plan.blocked_chunk
        if blocked is not None:
            return Outcome(
                WAITING_ANSWER,
                f"waiting for your answer on chunk {blocked.id}: {blocked.question}",
            )
        now = clock.now()
        chunk = plan.next_chunk
        if chunk.scheduled_at is None:
            self._reschedule(plan, cfg, now)
            save_plan(self.paths.plan, plan)
        if chunk.scheduled_at > now:
            return Outcome(
                IDLE, f"next session at {chunk.scheduled_at:%a %H:%M}", chunk.scheduled_at
            )
        budget = schedule.session_budget(now, cfg.schedule)
        if budget is None:
            # Overdue, but a session started now would not end inside working
            # time: move the remaining sessions to the next free slots.
            self._reschedule(plan, cfg, now)
            save_plan(self.paths.plan, plan)
            return Outcome(
                IDLE,
                f"outside working hours; next session at {chunk.scheduled_at:%a %H:%M}",
                chunk.scheduled_at,
            )
        entry = self._run_session(cfg, clock, budget.total_seconds())
        return Outcome(SESSION, f"session {entry['session']}: {entry['status']}", entry=entry)

    def _reschedule(self, plan: Plan, cfg: Config, now: datetime) -> None:
        """Give every unfinished chunk a fresh slot, starting from ``now``."""
        remaining = [chunk for chunk in plan.chunks if chunk.status != DONE]
        slots = schedule.plan_slots(
            len(remaining), now, cfg.schedule, last_session_end=self._last_session_end(plan)
        )
        for chunk, slot in zip(remaining, slots):
            chunk.scheduled_at = slot

    def _last_session_end(self, plan: Plan) -> datetime | None:
        sessions = self.journal.sessions(plan.slug)
        return datetime.fromisoformat(sessions[-1]["ended_at"]) if sessions else None

    # ---- one session

    def _run_session(self, cfg: Config, clock: Clock, budget_seconds: float) -> dict:
        # Cold start: the session's whole memory is read from disk, right here.
        context = read_context(self.paths.state_dir)
        plan = context.plan
        chunk = plan.next_chunk
        number = session_number(context.journal)
        language = cfg.report.language
        worktree = self.paths.worktree

        gitops.ensure_worktree(self.paths.root, worktree, plan.branch, plan.base_commit)
        start_head = gitops.head_commit(worktree)
        prompt = work_prompt(context, language)
        # Keep a minute of the slot for committing and reporting, so that the
        # report still leaves before the working stretch ends.
        wrap_up = min(WRAP_UP, budget_seconds * 0.1)
        budget = (budget_seconds - wrap_up) / clock.time_scale  # workday -> real seconds

        previous_end = self._last_session_end(plan) or plan.created_at
        started_at = clock.now()
        self.say(
            f"session {number} starts: chunk {chunk.id}/{plan.total} \"{chunk.title}\" "
            f"({self.backend(cfg).name} backend)",
            started_at,
        )

        result: SessionResult | None = None
        error: str | None = None
        commit: str | None = None
        files: list[dict[str, str]] = []
        real_start = clock.monotonic()
        try:
            reply = self.backend(cfg).run(
                Request(mode=WORK, prompt=prompt, cwd=worktree, timeout=budget, env=self._agent_env())
            )
            agent_seconds = clock.monotonic() - real_start
            result = parse_session_result(reply)
            prefix = "wip " if result.status == "blocked" else ""
            message = (
                f"mouwaddaf({prefix}{chunk.id}/{plan.total}): {chunk.title}\n\n"
                f"{result.summary}\n\nTask: {plan.task.splitlines()[0]}\nSession: {number}\n"
            )
            commit = gitops.commit_session(worktree, plan.branch, start_head, message)
            if commit:
                files = gitops.changed_files(worktree, commit)
        except (BackendError, GitError) as exc:
            agent_seconds = clock.monotonic() - real_start
            result, commit, files = None, None, []
            error = self._redact(" ".join(str(exc).split()))[:MAX_ERROR]
            self._discard(worktree, plan.branch, start_head)

        ended_at = clock.now()
        if result is None:
            status = "failed"
            chunk.attempts += 1
            if chunk.attempts >= cfg.backend.max_attempts:
                chunk.status = BLOCKED
                chunk.question = t(
                    "question.attempts", language, attempts=chunk.attempts, reason=error
                )
        elif result.status == "blocked":
            status = "blocked"
            chunk.status = BLOCKED
            chunk.question = result.question
        else:
            status = "done"
            chunk.status = DONE
            chunk.commit = commit
            chunk.completed_at = ended_at
            chunk.question = None

        if plan.blocked_chunk is not None:
            for later in plan.chunks:
                if later.status != DONE:
                    later.scheduled_at = None
        else:
            upcoming = plan.next_chunk
            if upcoming is not None and (
                status == "failed"
                or upcoming.scheduled_at is None
                or upcoming.scheduled_at < ended_at + schedule.min_gap(cfg.schedule)
            ):
                remaining = [c for c in plan.chunks if c.status != DONE]
                slots = schedule.plan_slots(
                    len(remaining), ended_at, cfg.schedule, last_session_end=ended_at
                )
                for later, slot in zip(remaining, slots):
                    later.scheduled_at = slot
        save_plan(self.paths.plan, plan)

        entry = self.journal.append(
            "session",
            ended_at,
            plan.slug,
            session=number,
            chunk_id=chunk.id,
            chunk_title=chunk.title,
            status=status,
            attempt=chunk.attempts + (1 if status != "failed" else 0),
            started_at=_iso(started_at),
            ended_at=_iso(ended_at),
            agent_seconds=round(agent_seconds, 3),
            waited_seconds=max(0, int((started_at - previous_end).total_seconds())),
            time_scale=clock.time_scale,
            summary=result.summary if result else "",
            next=result.next if result else "",
            manager_summary=result.manager_summary if result else "",
            question=chunk.question if chunk.status == BLOCKED else "",
            commit=commit,
            files=files,
            error=error or "",
            done_after=plan.done_count,
        )

        report = build_report(plan, entry, language)
        deliveries = send_report(report, self.notifiers(cfg), self.env)
        self.journal.append(
            "report",
            clock.now(),
            plan.slug,
            session=number,
            report_kind=report.kind,
            deliveries=[delivery.to_dict() for delivery in deliveries],
        )
        sent = ", ".join(
            f"{d.notifier}{'' if d.ok else ' FAILED (' + d.detail + ')'}" for d in deliveries
        )
        outcome = {"done": "done", "blocked": "blocked, question sent", "failed": "failed"}[status]
        detail = f"commit {commit[:7]}, {len(files)} file(s)" if commit else "no commit"
        self.say(
            f"session {number} {outcome}: {detail}; report -> {sent or 'no notifier configured'}",
            clock.now(),
        )
        return entry

    def _discard(self, worktree: Path, branch: str, start_head: str) -> None:
        """Put the dedicated worktree back to where the session started."""
        try:
            if gitops.current_branch(worktree) != branch:
                gitops.git(worktree, "checkout", "--force", branch)
            gitops.reset_worktree(worktree, start_head)
        except GitError:
            pass  # ensure_worktree repairs it at the start of the next session

    # ---- answer

    def answer(self, text: str) -> Plan:
        """Record the developer's answer and put the blocked chunk back to work."""
        text = " ".join(text.split())
        if not text:
            raise MouwaddafError('the answer is empty. Use `mouwaddaf answer "<text>"`.')
        cfg = self.config()
        clock = self.clock(cfg)
        lock = self._lock()
        if not lock.acquire():
            raise MouwaddafError("a session is running right now; try again when it ends")
        try:
            plan = self.load_plan()
            if plan is None:
                raise MouwaddafError("there is no task, so nothing to answer")
            chunk = plan.blocked_chunk
            if chunk is None:
                raise MouwaddafError("the agent is not waiting for an answer")
            now = clock.now()
            self.journal.append(
                "answer", now, plan.slug, chunk_id=chunk.id, question=chunk.question, text=text
            )
            chunk.status = PENDING
            chunk.question = None
            chunk.attempts = 0
            self._reschedule(plan, cfg, now)
            save_plan(self.paths.plan, plan)
            return plan
        finally:
            lock.release()

    # ---- run

    def run(self) -> int:
        """Foreground loop: run sessions as they come due until the task is done."""
        announced: tuple | None = None
        while True:
            cfg = self.config()
            clock = self.clock(cfg)
            outcome = self.tick()
            now = clock.now()
            if outcome.state == NO_TASK:
                self.say(outcome.message)
                return 1
            if outcome.state == COMPLETE:
                self.say(outcome.message + ". Going home.", now)
                return 0
            if outcome.state == SESSION:
                announced = None
                continue
            key = (outcome.state, outcome.next_at, outcome.message)
            if key != announced:
                if outcome.state == IDLE:
                    newspaper = t("status.newspaper", cfg.report.language)
                    self.say(f"{newspaper}... {outcome.message}", now)
                else:
                    self.say(outcome.message, now)
                announced = key
            if outcome.state == IDLE and outcome.next_at is not None:
                wait = min(max((outcome.next_at - now).total_seconds(), 1.0), IDLE_POLL)
            else:
                wait = BLOCKED_POLL
            clock.sleep(wait)

    # ---- status and inspect (data; rendering lives in views.py)

    def status(self) -> dict:
        cfg = self.config()
        clock = self.clock(cfg)
        now = clock.now()
        plan = self.load_plan()
        data: dict = {
            "now": _iso(now),
            "language": cfg.report.language,
            "backend": cfg.backend.name,
            "time_scale": clock.time_scale,
        }
        if plan is None:
            data.update(state=NO_TASK, activity="no task yet")
            return data
        upcoming = plan.next_chunk
        blocked = plan.blocked_chunk
        lock = self._lock()
        working = not lock.acquire()
        if not working:
            lock.release()
        next_at = upcoming.scheduled_at if upcoming is not None and blocked is None else None
        due = False
        if next_at is not None and next_at <= now:
            if schedule.is_valid_start(now, cfg.schedule):
                due = True
            else:  # overdue, but it cannot run now: the next tick will move it here
                next_at = schedule.next_slot(now, cfg.schedule)
        newspaper = t("status.newspaper", cfg.report.language)
        if plan.complete:
            state, activity = COMPLETE, "task complete: gone home"
        elif working:
            state, activity = "working", "at the desk: a session is running"
        elif blocked is not None:
            state, activity = WAITING_ANSWER, "waiting for your answer"
        else:
            state = IDLE
            if due:
                activity = f"{newspaper}; a session is due, run `mouwaddaf tick` or `run`"
            elif schedule.in_lunch(now, cfg.schedule):
                activity = f"{newspaper} over lunch"
            elif not schedule.in_working_hours(now, cfg.schedule):
                activity = f"off the clock, {newspaper} at home"
            else:
                activity = newspaper
        data.update(
            state=state,
            activity=activity,
            task=plan.task,
            slug=plan.slug,
            branch=plan.branch,
            done=plan.done_count,
            total=plan.total,
            next_session_at=_iso(next_at),
            next_in_seconds=(
                max(0, int((next_at - now).total_seconds())) if next_at is not None else None
            ),
            question=blocked.question if blocked is not None else None,
            chunks=[
                {
                    "id": chunk.id,
                    "title": chunk.title,
                    "status": chunk.status,
                    "scheduled_at": _iso(chunk.scheduled_at),
                    "commit": chunk.commit,
                    "attempts": chunk.attempts,
                }
                for chunk in plan.chunks
            ],
        )
        return data

    def inspect(self) -> dict:
        """The true timeline: per session, real agent time against waiting time."""
        cfg = self.config()
        clock = self.clock(cfg)
        plan = self.load_plan()
        if plan is None:
            return {"state": NO_TASK, "sessions": []}
        entries = self.journal.read(slug=plan.slug)
        rows = []
        total_agent = total_wait = total_wait_real = total_answer_wait = 0.0
        pending_question_at: datetime | None = None
        answer_wait = 0.0
        for entry in entries:
            kind = entry.get("kind")
            if kind == "answer" and pending_question_at is not None:
                answer_wait += (
                    datetime.fromisoformat(entry["at"]) - pending_question_at
                ).total_seconds()
                pending_question_at = None
            if kind != "session":
                continue
            scale = float(entry.get("time_scale") or 1.0)
            waited = float(entry.get("waited_seconds", 0))
            rows.append(
                {
                    "session": entry["session"],
                    "chunk_id": entry["chunk_id"],
                    "chunk_title": entry["chunk_title"],
                    "status": entry["status"],
                    "started_at": entry["started_at"],
                    "ended_at": entry["ended_at"],
                    "agent_seconds": float(entry.get("agent_seconds", 0)),
                    "waited_seconds": waited,
                    "waited_real_seconds": waited / scale,
                    "waited_for_answer_seconds": answer_wait,
                    "commit": entry.get("commit"),
                    "time_scale": scale,
                }
            )
            total_agent += float(entry.get("agent_seconds", 0))
            total_wait += waited
            total_wait_real += waited / scale
            total_answer_wait += answer_wait
            answer_wait = 0.0
            if entry.get("question"):
                pending_question_at = datetime.fromisoformat(entry["ended_at"])
        elapsed_real = total_agent + total_wait_real
        return {
            "state": "ok",
            "task": plan.task,
            "slug": plan.slug,
            "branch": plan.branch,
            "created_at": _iso(plan.created_at),
            "now": _iso(clock.now()),
            "done": plan.done_count,
            "total": plan.total,
            "time_scale": clock.time_scale,
            "sessions": rows,
            "totals": {
                "agent_seconds": round(total_agent, 3),
                "waited_seconds": total_wait,
                "waited_real_seconds": round(total_wait_real, 3),
                "waited_for_answer_seconds": total_answer_wait,
                "agent_share": (total_agent / elapsed_real) if elapsed_real > 0 else 0.0,
            },
        }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value is not None else None


__all__ = [
    "BUSY",
    "COMPLETE",
    "IDLE",
    "NO_TASK",
    "SESSION",
    "WAITING_ANSWER",
    "Engine",
    "Outcome",
    "Paths",
    "init_project",
    "resolve_clock",
]
