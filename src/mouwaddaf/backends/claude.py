"""Claude Code, headless.

Flags used (checked against ``claude --help``, Claude Code 2.1):

``-p/--print``              non-interactive: print the response and exit
``--output-format json``    one JSON envelope whose ``result`` is the final text
``--no-session-persistence``  nothing is saved, so no session can be resumed
``--permission-mode``       ``plan`` while planning (read-only); configurable
                            (default ``acceptEdits``) while working
``--allowedTools``          tools that run without a permission prompt
``--model``                 optional

The prompt is sent on stdin, so its length is never a command-line problem.
"""

from __future__ import annotations

import json

from ..config import ClaudeConfig
from ..errors import BackendError
from .base import PLAN, Backend, Request, run_process

READ_ONLY_TOOLS = ("Read", "Glob", "Grep")


class ClaudeBackend(Backend):
    name = "claude"

    def __init__(self, cfg: ClaudeConfig):
        self.cfg = cfg

    def argv(self, mode: str) -> list[str]:
        argv = [self.cfg.bin, "-p", "--output-format", "json", "--no-session-persistence"]
        if mode == PLAN:
            argv += ["--permission-mode", "plan", "--allowedTools", ",".join(READ_ONLY_TOOLS)]
        else:
            argv += ["--permission-mode", self.cfg.permission_mode]
            if self.cfg.allowed_tools:
                argv += ["--allowedTools", ",".join(self.cfg.allowed_tools)]
        if self.cfg.model:
            argv += ["--model", self.cfg.model]
        argv += list(self.cfg.extra_args)
        return argv

    def run(self, request: Request) -> str:
        stdout = run_process(
            self.argv(request.mode), request, stdin=request.prompt, label="claude"
        )
        return extract_result(stdout)


def extract_result(stdout: str) -> str:
    """The final text from ``--output-format json`` output."""
    try:
        envelope = json.loads(stdout)
    except json.JSONDecodeError:
        return stdout  # an older or reconfigured CLI printing plain text
    if isinstance(envelope, list):  # some versions print the whole event list
        results = [e for e in envelope if isinstance(e, dict) and e.get("type") == "result"]
        envelope = results[-1] if results else {}
    if not isinstance(envelope, dict):
        return stdout
    if envelope.get("is_error"):
        detail = envelope.get("result") or envelope.get("subtype") or "unknown error"
        raise BackendError(f"claude: reported an error: {str(detail)[:400]}")
    result = envelope.get("result")
    if not isinstance(result, str) or not result.strip():
        raise BackendError(
            f"claude: finished without a result ({envelope.get('subtype', 'no text returned')})"
        )
    return result
