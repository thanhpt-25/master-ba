"""What an earlier slice of a run had to fix, told to the later slices (spec 67).

No model is asked: a gate problem is keyed by its text without the path and the values that
differ (a cause signature, spec 47 section 6.1), a review blocker by its checklist id.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from masterba.impl.agents import CodeIssue
from masterba.impl.causes import normalised
from masterba.impl.review import issue_line

DEFAULT_LINES = 5
KEY_CHARS = 120
TEXT_CHARS = 300
COVERAGE_RUN = "the coverage run failed"
HEADING = "## Fixed in earlier slices of this run"

# `path:` or `path:line:` at the head of a gate problem (no space in a workspace path).
_PATH = re.compile(r"^[^\s:]+(?::\d+)?: ")


@dataclass(frozen=True)
class CarryNote:
    slice_id: str
    key: str
    text: str

    def to_json(self) -> dict[str, str]:
        return {"slice": self.slice_id, "key": self.key, "text": self.text}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "CarryNote":
        return cls(str(data["slice"]), str(data["key"]), str(data["text"]))


def _cut(text: str, limit: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."


def gate_key(problem: str) -> str | None:
    """The key of a code gate problem (section 2); None for a failed coverage run."""
    if problem.startswith(COVERAGE_RUN):
        return None
    body = _PATH.sub("", problem.strip(), count=1)
    return _cut(f"gate: {normalised(body)}", KEY_CHARS)


def review_key(issue: CodeIssue) -> str:
    return f"review: {issue.checklist_id}"


def gate_notes(slice_id: str, problems: Iterable[str]) -> list[CarryNote]:
    notes = []
    for problem in problems:
        key = gate_key(problem)
        if key is not None:
            notes.append(CarryNote(slice_id, key, _cut(problem, TEXT_CHARS)))
    return notes


def review_notes(slice_id: str, issues: Iterable[CodeIssue]) -> list[CarryNote]:
    return [CarryNote(slice_id, review_key(i), _cut(issue_line(i), TEXT_CHARS)) for i in issues]


def keep_last(pending: dict[str, CarryNote], notes: Iterable[CarryNote]) -> None:
    """One note per key for a slice, the last one (section 2)."""
    for note in notes:
        pending.pop(note.key, None)
        pending[note.key] = note


def chosen(
    notes: Sequence[CarryNote], before: str | None, limit: int
) -> list[tuple[str, list[str], str]]:
    """The keys to show, with the slices that noted each and the last text (section 3).

    `before`: the slice the brief is for; its own notes are not shown to it.
    """
    if limit <= 0:
        return []
    slices: dict[str, list[str]] = {}
    text: dict[str, str] = {}
    last: dict[str, int] = {}
    for at, note in enumerate(notes):
        if note.slice_id == before:
            continue
        seen = slices.setdefault(note.key, [])
        if note.slice_id not in seen:
            seen.append(note.slice_id)
        text[note.key] = note.text
        last[note.key] = at
    order = sorted(slices, key=lambda k: (-len(slices[k]), -last[k]))
    return [(k, slices[k], text[k]) for k in order[:limit]]


def carry_lines(notes: Sequence[CarryNote], before: str | None, limit: int) -> list[str]:
    """The section of a slice's brief; empty when nothing is to be shown."""
    picked = chosen(notes, before, limit)
    if not picked:
        return []
    return [
        HEADING,
        "",
        "Earlier slices of this run were stopped for these and had to fix them. Do not make "
        "the same mistake here.",
        "",
        *(f"- ({', '.join(where)}) {text}" for _, where, text in picked),
        "",
    ]


def carried_keys(notes: Sequence[CarryNote], before: str | None, limit: int) -> list[str]:
    return [k for k, _, _ in chosen(notes, before, limit)]


__all__ = [
    "DEFAULT_LINES",
    "HEADING",
    "CarryNote",
    "carried_keys",
    "carry_lines",
    "chosen",
    "gate_key",
    "gate_notes",
    "keep_last",
    "review_key",
    "review_notes",
]
