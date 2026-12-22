"""Any other agent: a shell command template.

``{prompt}`` is replaced by the prompt, shell-quoted. ``{prompt_file}`` is
replaced by the (quoted) path of a temporary file containing the prompt, for
tools that prefer a file or have short argument limits. ``{mode}`` is ``plan``
or ``work``. The command runs in the session directory; whatever it prints on
stdout is taken as the agent's reply.
"""

from __future__ import annotations

import os
import shlex
import tempfile

from ..config import CommandConfig
from ..errors import BackendError
from .base import PLAN, Backend, Request, run_process


def render_command(template: str, prompt: str, prompt_file: str, mode: str) -> str:
    """Fill the template. Single pass, so braces inside the prompt are left alone."""
    replacements = {
        "{prompt}": shlex.quote(prompt),
        "{prompt_file}": shlex.quote(prompt_file),
        "{mode}": mode,
    }
    out, index = [], 0
    while index < len(template):
        for token, value in replacements.items():
            if template.startswith(token, index):
                out.append(value)
                index += len(token)
                break
        else:
            out.append(template[index])
            index += 1
    return "".join(out)


class CommandBackend(Backend):
    name = "command"

    def __init__(self, cfg: CommandConfig):
        if not cfg.template:
            raise BackendError("backend.command.template is empty")
        self.cfg = cfg

    def template_for(self, mode: str) -> str:
        if mode == PLAN and self.cfg.plan_template:
            return self.cfg.plan_template
        return self.cfg.template

    def run(self, request: Request) -> str:
        handle, prompt_file = tempfile.mkstemp(prefix="mouwaddaf-prompt-", suffix=".md")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(request.prompt)
            command = render_command(
                self.template_for(request.mode), request.prompt, prompt_file, request.mode
            )
            stdout = run_process(command, request, shell=True, label="command")
        finally:
            try:
                os.unlink(prompt_file)
            except OSError:
                pass
        if not stdout.strip():
            raise BackendError("command: the command printed nothing on stdout")
        return stdout
