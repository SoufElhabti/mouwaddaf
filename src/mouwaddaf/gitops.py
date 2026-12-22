"""Git plumbing. Every call is a plain ``git`` subprocess.

Invariants enforced here and in the engine:

* work is committed only to a ``mouwaddaf/<slug>`` branch, checked out in a
  dedicated worktree (``.mouwaddaf/worktree``), never to the branch the
  developer has checked out;
* mouwaddaf itself never runs ``git push``, and the agent's environment gets a
  ``pre-push`` hook that refuses to push.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from .config import BRANCH_PREFIX, DIR_NAME, HOOKS_DIR
from .errors import GitError

_FALLBACK_IDENTITY = ("-c", "user.name=mouwaddaf", "-c", "user.email=mouwaddaf@localhost")

PRE_PUSH_HOOK = """\
#!/bin/sh
# Installed by mouwaddaf for agent sessions only (via core.hooksPath in the
# agent's environment). Your own `git push` is not affected.
echo "mouwaddaf: pushing is disabled during agent sessions; work stays local." >&2
exit 1
"""


def git(cwd: Path, *args: str, check: bool = True, env: dict | None = None) -> str:
    """Run git and return stripped stdout."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except FileNotFoundError as exc:
        raise GitError("git is not installed or not on PATH") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError(f"git {' '.join(args[:2])} failed: {detail}")
    return proc.stdout.strip()


def git_ok(cwd: Path, *args: str) -> bool:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    return proc.returncode == 0


def repo_root(start: Path) -> Path:
    """The top-level directory of the git repository containing ``start``."""
    try:
        top = git(start, "rev-parse", "--show-toplevel")
    except GitError as exc:
        raise GitError(
            f"{start} is not inside a git repository. Run `git init` first."
        ) from exc
    return Path(top)


def head_commit(cwd: Path) -> str:
    try:
        return git(cwd, "rev-parse", "--verify", "HEAD")
    except GitError as exc:
        raise GitError(
            "this repository has no commits yet. Make an initial commit first "
            "(the work branch needs something to start from)."
        ) from exc


def current_branch(cwd: Path) -> str | None:
    """The checked-out branch name, or ``None`` for a detached HEAD."""
    proc = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def branch_exists(root: Path, branch: str) -> bool:
    return git_ok(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")


def unique_branch(root: Path, slug: str) -> tuple[str, str]:
    """A ``(slug, branch)`` pair whose branch does not exist yet."""
    candidate, number = slug, 1
    while branch_exists(root, BRANCH_PREFIX + candidate):
        number += 1
        candidate = f"{slug}-{number}"
    return candidate, BRANCH_PREFIX + candidate


def exclude_state_dir(root: Path) -> None:
    """Keep ``.mouwaddaf/`` out of git without touching the user's .gitignore."""
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = root / common
    exclude = common / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    line = f"/{DIR_NAME}/"
    if line not in existing.splitlines():
        with open(exclude, "a", encoding="utf-8") as handle:
            if existing and not existing.endswith("\n"):
                handle.write("\n")
            handle.write(line + "\n")


def ensure_worktree(root: Path, worktree: Path, branch: str, base_commit: str) -> None:
    """Make sure ``worktree`` exists, is clean, and has ``branch`` checked out."""
    _require_work_branch(branch)
    git(root, "worktree", "prune")
    if not branch_exists(root, branch):
        git(root, "branch", branch, base_commit)
    try:
        if not (worktree / ".git").exists():
            if worktree.exists() and any(worktree.iterdir()):
                raise GitError(f"{worktree} exists but is not a git worktree; remove it")
            worktree.parent.mkdir(parents=True, exist_ok=True)
            git(root, "worktree", "add", str(worktree), branch)
        if current_branch(worktree) != branch:
            git(worktree, "checkout", "--force", branch)
    except GitError as exc:
        raise GitError(
            f"could not prepare the session worktree for {branch}: {exc} "
            f"(if you have {branch} checked out yourself, switch to another branch: "
            "sessions need it in their own worktree)"
        ) from exc
    reset_worktree(worktree, "HEAD")


def reset_worktree(worktree: Path, commit: str) -> None:
    """Throw away everything in the dedicated worktree since ``commit``."""
    _require_worktree(worktree)
    git(worktree, "reset", "--hard", commit)
    git(worktree, "clean", "-fd")


def commit_session(worktree: Path, branch: str, start_head: str, message: str) -> str | None:
    """Turn everything the session changed into exactly one commit on ``branch``.

    If the agent made commits of its own they are folded into that one commit.
    Returns the new commit hash, or ``None`` when nothing changed.
    """
    _require_work_branch(branch)
    _require_worktree(worktree)
    actual = current_branch(worktree)
    if actual != branch:
        raise GitError(
            f"the agent left the worktree on {actual or 'a detached HEAD'} instead of "
            f"{branch}; refusing to commit"
        )
    if head_commit(worktree) != start_head:
        if not git_ok(worktree, "merge-base", "--is-ancestor", start_head, "HEAD"):
            raise GitError("the agent rewrote history on the work branch; refusing to commit")
        git(worktree, "reset", "--soft", start_head)
    git(worktree, "add", "-A")
    if git_ok(worktree, "diff", "--cached", "--quiet"):
        return None
    identity: tuple[str, ...] = ()
    if not git_ok(worktree, "config", "user.email") or not git_ok(worktree, "config", "user.name"):
        identity = _FALLBACK_IDENTITY
    git(worktree, *identity, "commit", "-m", message)
    return head_commit(worktree)


def changed_files(cwd: Path, commit: str) -> list[dict[str, str]]:
    """``[{"status": "A"|"M"|"D"|..., "path": ...}]`` for one commit."""
    out = git(
        cwd, "diff-tree", "--no-commit-id", "--name-status", "-r", "--no-renames", commit
    )
    files = []
    for line in out.splitlines():
        status, _, path = line.partition("\t")
        if path:
            files.append({"status": status.strip()[:1], "path": path.strip()})
    return files


def count_commits(root: Path, base: str, branch: str) -> int:
    return int(git(root, "rev-list", "--count", f"{base}..{branch}"))


def install_push_guard(state_dir: Path) -> Path:
    """Write the hooks directory used for agent sessions and return its path."""
    hooks = state_dir / HOOKS_DIR
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-push"
    hook.write_text(PRE_PUSH_HOOK, encoding="utf-8")
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hooks


def agent_env(base_env: dict[str, str], hooks_dir: Path, secret_names: tuple[str, ...]) -> dict:
    """The environment an agent session runs in.

    * webhook secrets are removed, so the agent cannot read or leak them;
    * ``core.hooksPath`` points at the push guard, so ``git push`` fails.
    """
    env = {key: value for key, value in base_env.items() if key not in secret_names}
    try:
        index = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        index = 0
    env["GIT_CONFIG_COUNT"] = str(index + 1)
    env[f"GIT_CONFIG_KEY_{index}"] = "core.hooksPath"
    env[f"GIT_CONFIG_VALUE_{index}"] = str(hooks_dir)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _require_work_branch(branch: str) -> None:
    if not branch.startswith(BRANCH_PREFIX) or len(branch) <= len(BRANCH_PREFIX):
        raise GitError(f"refusing to work on {branch!r}: not a {BRANCH_PREFIX}* branch")


def _require_worktree(worktree: Path) -> None:
    if worktree.parent.name != DIR_NAME:
        raise GitError(f"refusing to modify {worktree}: not mouwaddaf's own worktree")


def default_env() -> dict[str, str]:
    return dict(os.environ)
