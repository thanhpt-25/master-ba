"""Minimal git wrapper: one business action equals one commit."""

import fcntl
import os
import re
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from masterba.trace_store.errors import GitError

# Spec 23 section 10: the person a commit is made for; the committer stays the server identity.
_AUTHOR: ContextVar[str | None] = ContextVar("masterba_commit_author", default=None)


def author_line(name: str) -> str:
    """`Name <email>` for a signed-in user; `.invalid` says the address is not a mailbox."""
    clean = "".join(ch for ch in name if ch.isprintable() and ch not in "<>\n")
    return f"{clean} <{clean}@masterba.invalid>"


@contextmanager
def acting_as(name: str | None) -> Iterator[None]:
    """Commits made inside the block have `name` as author (no change when `name` is None)."""
    token = _AUTHOR.set(author_line(name) if name else None)
    try:
        yield
    finally:
        _AUTHOR.reset(token)


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def git_text(args: list[str], cwd: Path) -> str | None:
    """The output of a read-only git command, or None when it fails."""
    result = _run(args, cwd)
    return result.stdout if result.returncode == 0 else None


# Spec 41: maintenance that a commit starts runs in the foreground, inside the commit lock.
FOREGROUND_MAINTENANCE = ["-c", "gc.autoDetach=false", "-c", "maintenance.autoDetach=false"]
# Spec 41 section 2: waits before running a command again while another process holds a lock.
LOCK_WAITS = (0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 30.0)
sleep = time.sleep  # replaced in tests
_LOCK_FILE = re.compile(r"Unable to create '([^']+\.lock)': File exists")


def _locked(result: subprocess.CompletedProcess[str]) -> bool:
    return ".lock': File exists" in result.stderr or "cannot lock ref" in result.stderr


def _run_waiting(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a writing git command; while a lock file blocks it, wait and run it again."""
    result = _run([*FOREGROUND_MAINTENANCE, *args], cwd)
    for wait in LOCK_WAITS:
        if result.returncode == 0 or not _locked(result):
            return result
        sleep(wait)
        result = _run([*FOREGROUND_MAINTENANCE, *args], cwd)
    if result.returncode != 0 and _locked(result):
        found = _LOCK_FILE.search(result.stderr)
        where = found.group(1) if found else "a git lock file"
        raise GitError(
            f"{result.stderr.strip()}\n{where} is still held after waiting; it may be stale "
            "(left by a git process that crashed) and can be removed once no git process runs"
        )
    return result


@contextmanager
def _commit_lock(cwd: Path) -> Iterator[None]:
    """One add/commit at a time per repository, across threads and processes.

    A dashboard upload, a stage job and the CLI may commit at the same moment; without this
    two `git commit` runs collide on `.git/index.lock` and one action fails halfway.
    """
    found = _run(["rev-parse", "--git-common-dir"], cwd)
    if found.returncode != 0:
        raise GitError(found.stderr.strip() or f"{cwd} is not inside a git work tree")
    git_dir = Path(found.stdout.strip())
    lock = (git_dir if git_dir.is_absolute() else cwd / git_dir) / "masterba-commit.lock"
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def commit_paths(cwd: Path, paths: list[Path], message: str) -> bool:
    """Commit exactly `paths` as one commit; return False when nothing changed."""
    rels = [str(p) for p in paths]
    with _commit_lock(cwd):
        added = _run_waiting(["add", "--", *rels], cwd)
        if added.returncode != 0:
            raise GitError(added.stderr.strip())
        staged = _run(["diff", "--cached", "--quiet", "--", *rels], cwd)
        if staged.returncode == 0:
            return False
        if staged.returncode != 1:
            raise GitError(staged.stderr.strip())
        author = _AUTHOR.get()
        extra = [f"--author={author}"] if author else []
        committed = _run_waiting(["commit", "-q", *extra, "-m", message, "--", *rels], cwd)
        if committed.returncode != 0:
            raise GitError(committed.stderr.strip() or committed.stdout.strip())
        return True


def restore_paths(cwd: Path, paths: list[Path]) -> None:
    """Put `paths` back to their last commit: edits are undone, untracked files removed.

    Files that git ignores are kept. Used when a run resumes after it stopped half way.
    """
    rels = [str(p) for p in paths]
    with _commit_lock(cwd):
        tracked = _run(["ls-files", "--", *rels], cwd).stdout.strip()
        steps = [["clean", "-fdq", "--", *rels]]
        if tracked:
            steps.insert(0, ["restore", "--source=HEAD", "--staged", "--worktree", "--", *rels])
        for args in steps:
            done = _run_waiting(args, cwd)
            if done.returncode != 0:
                raise GitError(done.stderr.strip())


def ensure_ready(cwd: Path) -> None:
    """Fail early unless `cwd` is in a git work tree that can make commits."""
    inside = _run(["rev-parse", "--is-inside-work-tree"], cwd)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise GitError(f"{cwd} is not inside a git work tree")
    # The container sets the author through GIT_AUTHOR_* variables instead of git config.
    for key, variable in (("user.name", "GIT_AUTHOR_NAME"), ("user.email", "GIT_AUTHOR_EMAIL")):
        if not os.environ.get(variable) and not _run(["config", key], cwd).stdout.strip():
            raise GitError(f"git {key} is not configured")
