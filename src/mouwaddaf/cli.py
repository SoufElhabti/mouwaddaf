"""Command line interface: ``mouwaddaf <command>``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TextIO

from . import __version__
from .clock import Clock
from .config import BACKENDS, DIR_NAME, LANGUAGES, NOTIFIERS
from .engine import BUSY, IDLE, Engine, init_project
from .errors import MouwaddafError
from .views import render_inspect, render_status

DESCRIPTION = """\
mouwaddaf makes a coding agent work on a task the way an employee would:
in spaced sessions across the workday, with a written journal, and a progress
report after every session that you can forward to your manager.
"""

EPILOG = """\
typical use:
  mouwaddaf init
  mouwaddaf start "Add a /health endpoint with tests"
  mouwaddaf run            # or put `mouwaddaf tick` in cron
  mouwaddaf status
  mouwaddaf inspect
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mouwaddaf",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"mouwaddaf {__version__}")
    parser.add_argument(
        "-C",
        dest="directory",
        default=".",
        metavar="DIR",
        help="run as if started in DIR (default: the current directory)",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_init = sub.add_parser("init", help=f"create {DIR_NAME}/ in the current git repository")
    p_init.add_argument("--backend", choices=BACKENDS, default="claude")
    p_init.add_argument("--language", choices=LANGUAGES, default="en")
    p_init.add_argument(
        "--notifiers",
        default="console,file",
        metavar="LIST",
        help=f"comma-separated, from: {', '.join(NOTIFIERS)} (default: console,file)",
    )
    p_init.add_argument("--force", action="store_true", help="rewrite an existing config.toml")

    p_start = sub.add_parser("start", help="split a task into chunks and schedule the sessions")
    p_start.add_argument(
        "task", nargs="?", help=f"the task (default: the contents of {DIR_NAME}/task.md)"
    )
    p_start.add_argument(
        "--force", action="store_true", help="abandon an unfinished task and start this one"
    )

    sub.add_parser("run", help="foreground loop: run sessions as they come due")
    sub.add_parser("tick", help="run one due session, if any, and exit (for cron)")

    p_status = sub.add_parser("status", help="show progress and what the agent is doing now")
    p_status.add_argument("--json", action="store_true", help="machine-readable output")

    p_inspect = sub.add_parser(
        "inspect", help="the true timeline: real agent time vs. waiting time"
    )
    p_inspect.add_argument("--json", action="store_true", help="machine-readable output")

    p_answer = sub.add_parser("answer", help="answer the agent's question and unblock it")
    p_answer.add_argument("text", help="your answer")
    return parser


def main(
    argv: list[str] | None = None,
    clock: Clock | None = None,
    env: dict[str, str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Entry point. ``clock``, ``env`` and ``out`` exist so tests can inject them."""
    parser = build_parser()
    args = parser.parse_args(argv)
    stream = out or sys.stdout

    def emit(text: str = "") -> None:
        stream.write(text + "\n")
        stream.flush()

    if args.command is None:
        parser.print_help(stream)
        return 0
    try:
        cwd = Path(args.directory).resolve()
        if args.command == "init":
            return _init(args, cwd, emit)
        engine = Engine(cwd, clock=clock, env=env, out=out)
        if args.command == "start":
            return _start(engine, args, emit)
        if args.command == "tick":
            outcome = engine.tick()
            if outcome.state == IDLE:
                emit(f"mouwaddaf: nothing due; {outcome.message}")
            elif outcome.state == BUSY:
                emit(f"mouwaddaf: {outcome.message}")
            elif outcome.entry is None:
                emit(f"mouwaddaf: {outcome.message}")
            return 0
        if args.command == "run":
            return engine.run()
        if args.command == "status":
            data = engine.status()
            emit(json.dumps(data, indent=2, ensure_ascii=False) if args.json else render_status(data))
            return 0
        if args.command == "inspect":
            data = engine.inspect()
            emit(json.dumps(data, indent=2, ensure_ascii=False) if args.json else render_inspect(data))
            return 0
        if args.command == "answer":
            plan = engine.answer(args.text)
            upcoming = plan.next_chunk
            emit(
                "Answer recorded. The agent picks the work back up at "
                f"{upcoming.scheduled_at:%a %H:%M} (chunk {upcoming.id}/{plan.total})."
            )
            return 0
    except MouwaddafError as exc:
        sys.stderr.write(f"mouwaddaf: error: {exc}\n")
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("\nmouwaddaf: stopped. Nothing is lost; run it again to continue.\n")
        return 130
    parser.error(f"unknown command {args.command!r}")
    return 2


def _init(args, cwd: Path, emit) -> int:
    notifiers = tuple(name.strip() for name in args.notifiers.split(",") if name.strip())
    unknown = [name for name in notifiers if name not in NOTIFIERS]
    if unknown:
        raise MouwaddafError(
            f"unknown notifier(s): {', '.join(unknown)}. Choose from {', '.join(NOTIFIERS)}."
        )
    paths = init_project(
        cwd, backend=args.backend, language=args.language, notifiers=notifiers, force=args.force
    )
    emit(f"Created {paths.state_dir}/")
    emit("  config.toml    working hours, backend, notifiers, language")
    emit("  task.md        the task (written by `mouwaddaf start`)")
    emit("  plan.json      the chunks and their schedule")
    emit("  journal.jsonl  append-only log of every session")
    emit(f"Backend: {args.backend}. Reports: {', '.join(notifiers)} ({args.language}).")
    emit('Next: mouwaddaf start "<task>"')
    return 0


def _start(engine: Engine, args, emit) -> int:
    emit("Asking the agent to split the task into chunks...")
    plan = engine.start(args.task, force=args.force)
    emit(f"Task:   {plan.task.splitlines()[0]}")
    emit(f"Branch: {plan.branch} (from {plan.base_branch} at {plan.base_commit[:7]})")
    emit(f"Plan:   {plan.total} chunks, one session each")
    for chunk in plan.chunks:
        emit(f"  {chunk.id}. {chunk.scheduled_at:%a %H:%M}  {chunk.title}")
    emit("Run `mouwaddaf run` (foreground) or schedule `mouwaddaf tick` (cron).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
