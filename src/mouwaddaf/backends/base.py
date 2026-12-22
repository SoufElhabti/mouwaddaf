"""The backend interface and the subprocess helper the real backends share."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import BackendError

PLAN = "plan"
WORK = "work"
TAIL = 600


@dataclass(frozen=True)
class Request:
    mode: str  # PLAN or WORK
    prompt: str
    cwd: Path
    timeout: float | None = None  # real seconds
    env: dict[str, str] = field(default_factory=dict)


class Backend:
    """An agent that can be handed a prompt and returns its final text."""

    name = "backend"

    def run(self, request: Request) -> str:
        raise NotImplementedError


def run_process(
    argv: list[str] | str,
    request: Request,
    *,
    stdin: str | None = None,
    shell: bool = False,
    label: str = "agent",
) -> str:
    """Run a command to completion and return its stdout.

    Raises :class:`BackendError` when the command is missing, exits non-zero
    or runs past the session's time budget.
    """
    try:
        proc = subprocess.run(
            argv,
            input=stdin,
            cwd=str(request.cwd),
            env=request.env or None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=request.timeout,
            shell=shell,
        )
    except FileNotFoundError as exc:
        program = argv if isinstance(argv, str) else argv[0]
        raise BackendError(
            f"{label}: `{program}` was not found. Is it installed and on PATH?"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BackendError(
            f"{label}: ran past the session's time budget "
            f"({int(request.timeout or 0)}s) and was stopped"
        ) from exc
    except OSError as exc:
        raise BackendError(f"{label}: could not be started ({exc.strerror})") from exc
    if proc.returncode != 0:
        detail = (proc.stderr.strip() or proc.stdout.strip())[-TAIL:]
        raise BackendError(f"{label}: exited with status {proc.returncode}: {detail}")
    return proc.stdout
