"""Concurrent commits in one repository (review finding: `.git/index.lock` collisions)."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from masterba.trace_store import git
from masterba.trace_store.errors import GitError
from masterba.trace_store.git import commit_paths

WRITERS = 8


def test_concurrent_commits_all_land(git_repo: Path) -> None:
    def write(n: int) -> bool:
        path = git_repo / f"file-{n}.txt"
        path.write_text(f"content {n}\n", encoding="utf-8")
        return commit_paths(git_repo, [path], f"test: commit {n}")

    with ThreadPoolExecutor(max_workers=WRITERS) as pool:
        results = list(pool.map(write, range(WRITERS)))
    assert results == [True] * WRITERS
    log = subprocess.run(
        ["git", "log", "--format=%s"], cwd=git_repo, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert sorted(s for s in log if s.startswith("test: commit")) == sorted(
        f"test: commit {n}" for n in range(WRITERS)
    )
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=git_repo, capture_output=True, text=True, check=True
    ).stdout
    assert status == ""  # the lock file lives in .git, not in the work tree


def test_a_commit_waits_for_a_lock_held_by_another_git(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = git_repo / ".git" / "index.lock"
    lock.write_text("", encoding="utf-8")
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        lock.unlink(missing_ok=True)  # the other git finishes during the wait

    monkeypatch.setattr(git, "sleep", sleep)
    path = git_repo / "a.txt"
    path.write_text("a\n", encoding="utf-8")
    assert commit_paths(git_repo, [path], "test: after the lock") is True
    assert waits == [git.LOCK_WAITS[0]]


def test_a_lock_that_stays_names_the_file(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (git_repo / ".git" / "index.lock").write_text("", encoding="utf-8")
    waits: list[float] = []
    monkeypatch.setattr(git, "sleep", waits.append)
    path = git_repo / "b.txt"
    path.write_text("b\n", encoding="utf-8")
    with pytest.raises(GitError, match=r"index\.lock is still held after waiting; it may be stale"):
        commit_paths(git_repo, [path], "test: stuck")
    assert waits == list(git.LOCK_WAITS)


def test_other_failures_are_not_retried(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(git, "sleep", waits.append)
    with pytest.raises(GitError):
        commit_paths(git_repo, [git_repo / "missing.txt"], "test: no such file")
    assert waits == []


def test_writing_commands_keep_maintenance_in_the_foreground(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []
    real = git._run

    def spy(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        seen.append(args)
        return real(args, cwd)

    monkeypatch.setattr(git, "_run", spy)
    path = git_repo / "c.txt"
    path.write_text("c\n", encoding="utf-8")
    commit_paths(git_repo, [path], "test: foreground")
    writers = [args for args in seen if "add" in args or "commit" in args]
    assert len(writers) == 2
    for args in writers:
        assert args[:4] == git.FOREGROUND_MAINTENANCE
