# Spec 41 — Commits survive git's own background maintenance

Status: v0.1 (2026-12-06), draft for the owner. Sources: [01-data-contracts.md](01-data-contracts.md) (one business action is one commit), [11-hardening.md](11-hardening.md).

## Goal

A run must not die because git is busy with its own housekeeping. On 2026-12-06 RUN-0026 (Basic Design, copy of PRJ-001) accepted its draft and then made about 100 commits in a row (three documents and 101 trace links). `git commit` starts `git gc --auto` in the background after enough commits; that detached gc was still repacking 25 seconds later, held `.git/HEAD.lock` when MasterBA made its next commit, and the run ended with `fatal: cannot lock ref 'HEAD': Unable to create '.../HEAD.lock': File exists`. The documents were written but `traceability/links.json` and the run summary were not committed. The same can happen in any project after a long run, or when the user's own git tool (an IDE, a `git fetch`) holds a lock.

## 1. No detached maintenance from MasterBA's commits

Every git command that `commit_paths` runs gets `-c gc.autoDetach=false -c maintenance.autoDetach=false`. Automatic maintenance still happens when git decides it is due, but in the foreground, inside the commit lock (`_commit_lock`), so the next MasterBA commit waits for it instead of colliding with it. The repository's own configuration is not changed.

## 2. Wait for a lock held by someone else

When `git add` or `git commit` fails because a lock file exists (stderr contains `.lock': File exists` or `cannot lock ref`), `commit_paths` waits and runs the same command again: after 0.2, 0.5, 1, 2, 4, 8, 15 and 30 seconds (about one minute in total). Any other failure raises `GitError` at once, as today. When the lock is still there after the last wait, `GitError` names the lock file and says it may be stale (left by a crashed git) and can be removed once no git process is running.

## Non-goals

No automatic removal of a lock file (it may belong to a live process). No change to the one-action-one-commit rule. No batching of the trace-link commits (a possible later change).

## Acceptance criteria

1. A commit started while `.git/index.lock` exists succeeds once the lock disappears within the waits.
2. A lock that never goes away raises `GitError` naming the lock file, after the waits (tests patch the waits).
3. A failure that is not about a lock is not retried.
4. The `add` and `commit` commands carry `gc.autoDetach=false` and `maintenance.autoDetach=false`.
5. `uv run pytest`, `ruff`, `mypy` pass; `11-code-map` describes the behaviour.
