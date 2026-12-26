"""The code review of a green slice: checklists, diff, normalising and settling (spec 44 4.5).

The reviewer model returns issues only; code decides what blocks. A later review of the same
slice may keep only some new blockers (spec 39 applied to files), so review rounds converge.
"""

import difflib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from masterba.agents.qa_reviewer import Checklist, checklist_path, load_checklist
from masterba.agents.requirements_analyst import load_system_prompt
from masterba.impl.agents import PROMPTS, CodeIssue, CodeReview
from masterba.impl.paths import layer_of
from masterba.impl.stack import StackProfile
from masterba.models import Layer
from masterba.models.enums import DocLanguage

CHECKLISTS = ("impl-ddd", "impl-security", "impl-ui")
MAX_DIFF_CHARS = 60_000
LATE_BLOCKER_CAP = 5
MAX_REVIEW_ROUNDS = 3
_LANGUAGE = {
    DocLanguage.JA: "Write `message` and `action_required` in Japanese (日本語).",
    DocLanguage.EN: "Write `message` and `action_required` in English.",
}
IssueKey = tuple[str, str | None]


def load_checklists() -> list[Checklist]:
    return [load_checklist(checklist_path(name)) for name in CHECKLISTS]


def reviewer_system(checklists: Sequence[Checklist], language: DocLanguage) -> str:
    text = load_system_prompt(PROMPTS / "impl-reviewer.md")
    for checklist in checklists:
        checks = "\n".join(f"- {c.id} ({c.severity}): {c.text}" for c in checklist.checks)
        text += f"\n\n## Checklist {checklist.stage}\n\n{checks}"
    return f"{text}\n\n## Output language\n\n{_LANGUAGE[language]}"


def diff_text(
    before: Mapping[str, str], after: Mapping[str, str], limit: int = MAX_DIFF_CHARS
) -> tuple[str, list[str]]:
    """A unified diff of the changed files, and the paths it covers."""
    paths = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    blocks: list[str] = []
    used = 0
    left: list[str] = []
    for path in paths:
        old = before.get(path, "").splitlines(keepends=True)
        new = after.get(path, "").splitlines(keepends=True)
        block = "".join(
            difflib.unified_diff(
                old,
                new,
                fromfile=f"a/{path}" if path in before else "/dev/null",
                tofile=f"b/{path}" if path in after else "/dev/null",
            )
        )
        if used + len(block) > limit:
            left.append(path)
            continue
        used += len(block)
        blocks.append(block if block.endswith("\n") else block + "\n")
    if left:
        blocks.append(f"(not shown, over the size limit: {', '.join(left)})\n")
    return "".join(blocks), paths


def key_of(issue: CodeIssue) -> IssueKey:
    return issue.checklist_id, issue.path


@dataclass(frozen=True)
class Settled:
    blockers: tuple[CodeIssue, ...]
    advisories: tuple[CodeIssue, ...]
    notes: tuple[str, ...]

    @property
    def keys(self) -> frozenset[IssueKey]:
        return frozenset(key_of(i) for i in self.blockers)


def _advisory(issue: CodeIssue) -> CodeIssue:
    return issue.model_copy(update={"severity": "advisory"})


def normalise(
    review: CodeReview,
    checklists: Sequence[Checklist],
    profile: StackProfile,
    diff_paths: Collection[str],
) -> tuple[list[CodeIssue], list[str]]:
    """Drop unknown checks, cap severities, clear foreign paths, and keep only actionable blocks."""
    checks = {c.id: c for checklist in checklists for c in checklist.checks}
    issues: list[CodeIssue] = []
    notes: list[str] = []
    for issue in review.issues:
        check = checks.get(issue.checklist_id)
        if check is None:
            notes.append(f"[{issue.checklist_id}] dropped (not a checklist entry)")
            continue
        if issue.path is not None and issue.path not in diff_paths:
            issue = issue.model_copy(update={"path": None})
        if issue.severity == "blocking":
            reason = None
            if check.severity == "advisory":
                reason = "advisory check"
            elif not (issue.action_required or "").strip():
                reason = "no action required"
            elif issue.path is not None and layer_of(profile, issue.path) is Layer.TEST:
                reason = "a test file; the coder may not change tests"
            if reason:
                issue = _advisory(issue)
                notes.append(
                    f"[{issue.checklist_id}] {issue.path or 'slice'}: downgraded ({reason})"
                )
        issues.append(issue)
    return issues, notes


def settle(
    issues: Sequence[CodeIssue],
    checklists: Sequence[Checklist],
    *,
    first: bool,
    previous: Collection[IssueKey],
    changed: Collection[str],
) -> Settled:
    """Spec 39 on files: after the first review, new blockers need a changed file or a key check."""
    keeps = {c.id for checklist in checklists for c in checklist.checks if c.keeps_blocking}
    blockers: list[CodeIssue] = []
    advisories: list[CodeIssue] = []
    notes: list[str] = []
    late = 0
    for issue in issues:
        if issue.severity != "blocking":
            advisories.append(issue)
            continue
        if first or key_of(issue) in previous:
            blockers.append(issue)
            continue
        qualifies = issue.checklist_id in keeps or (
            issue.path is not None and issue.path in changed
        )
        if qualifies and late < LATE_BLOCKER_CAP:
            late += 1
            blockers.append(issue)
            continue
        advisories.append(_advisory(issue))
        notes.append(
            f"[{issue.checklist_id}] {issue.path or 'slice'}: late blocker downgraded to advisory"
        )
    return Settled(tuple(blockers), tuple(advisories), tuple(notes))


def may_wait(issue: CodeIssue, checklists: Sequence[Checklist], unbuilt: Collection[str]) -> bool:
    """True when a blocker is for a slice still to be built (spec 47 section 5.6).

    What is unsafe now is repaired now: an entry of the security checklist never waits.
    """
    secure = {c.id for k in checklists if k.stage == "IMPL_SECURITY" for c in k.checks}
    return (
        issue.severity == "blocking" and issue.later in unbuilt and issue.checklist_id not in secure
    )


def issue_line(issue: CodeIssue) -> str:
    where = issue.path or "slice"
    action = f" Fix: {issue.action_required}" if issue.action_required else ""
    return f"[{issue.checklist_id}] {where}: {issue.message}{action}"


def stalled(counts: Sequence[int], same_set: bool) -> str | None:
    """Why review rounds stop converging (spec 37 section 2), else None."""
    if same_set:
        return "no progress: the reviewer raised the same blockers again"
    if len(counts) >= 3:
        a, b, c = counts[-3:]
        if a <= b <= c and c > 0:
            return "no progress: review blockers did not go down in 2 reviews"
    return None


__all__ = [
    "CHECKLISTS",
    "LATE_BLOCKER_CAP",
    "MAX_REVIEW_ROUNDS",
    "Settled",
    "diff_text",
    "issue_line",
    "key_of",
    "load_checklists",
    "may_wait",
    "normalise",
    "reviewer_system",
    "settle",
    "stalled",
]
