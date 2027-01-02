"""Failing test cases grouped by cause (spec 47 section 6.1); no model is asked.

A signature is the level, the step that failed (the setup or the case itself) and the message
without what differs from case to case: ids, numbers, dates and quoted values.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from masterba.impl.sandbox import SandboxResult
from masterba.models.enums import TestResult

MESSAGE_CHARS = 300
EXAMPLE_CHARS = 400
NO_MESSAGE = "(no message in the report)"
NOT_RUN = "(did not run)"

# What a browser test waited for tells two failures apart (section 6.6), quotes included.
_WAITED = re.compile(r"(?:Locator:|waiting for) .*", re.DOTALL)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
_DATE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?")
_CASE_ID = re.compile(r"\bTC[-_][A-Z]+[-_]\d+\b")
_QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|`[^`\n]*`")
# An HTTP status stays: 403 and 500 are different causes.
_NUMBER = re.compile(r"(?<![\w.])(?![45]\d\d(?![\w.]))[-+]?\d[\d.,:]*|(?<=[A-Za-z_-])\d+")
_SETUP = re.compile(
    r"before ?(?:all|each)\b|after ?(?:all|each)\b|\bhook\b|\bfixture|global.?setup|"
    r"\bset ?up (?:failed|of|step)|\bsupport/|\bconftest\b|error at setup|test setup",
    re.IGNORECASE,
)


@dataclass(frozen=True, order=True)
class Signature:
    level: str  # UT, IT or ST
    step: str  # setup or case
    message: str


@dataclass(frozen=True)
class Cause:
    signature: Signature
    cases: tuple[str, ...]
    example: str = field(default="", compare=False)

    @property
    def key(self) -> str:
        """The cause in one short line: it names the cause in the ledger and the checkpoint."""
        return f"{self.signature.level} {self.signature.step}: {self.signature.message[:120]}"

    def line(self) -> str:
        """One line for a log, a stop or the coder."""
        shown = ", ".join(self.cases[:5]) + (", ..." if len(self.cases) > 5 else "")
        return (
            f"{len(self.cases)} {self.signature.level} case(s), {self.signature.step}: "
            f"{self.example or self.signature.message} ({shown})"
        )

    def to_json(self) -> dict[str, object]:
        return {
            "level": self.signature.level,
            "step": self.signature.step,
            "message": self.example or self.signature.message,
            "count": len(self.cases),
            "cases": list(self.cases),
        }


def normalised(message: str) -> str:
    """The message without ids, numbers, dates and quoted values, on one line."""
    text = _ANSI.sub("", message)
    found = _WAITED.search(text)
    head, waited = (text[: found.start()], found[0]) if found else (text, "")
    for pattern, mark in (
        (_CASE_ID, "<case>"),
        (_UUID, "<id>"),
        (_DATE, "<date>"),
        (_QUOTED, "<value>"),
        (_NUMBER, "<n>"),
    ):
        head = pattern.sub(mark, head)
        waited = waited if pattern is _QUOTED else pattern.sub(mark, waited)
    return " ".join(f"{head} {waited}".split())[:MESSAGE_CHARS]


def signature(case_id: str, message: str) -> Signature:
    parts = case_id.split("-")
    level = parts[1] if len(parts) > 1 else case_id
    step = "setup" if _SETUP.search(message) else "case"
    return Signature(level, step, normalised(message) or NO_MESSAGE)


def group_causes(failures: Mapping[str, str]) -> list[Cause]:
    """The causes behind these failures (case id to message), the one with most cases first."""
    cases: dict[Signature, list[str]] = {}
    for case_id, message in failures.items():
        cases.setdefault(signature(case_id, message), []).append(case_id)
    causes = [
        Cause(
            found,
            tuple(sorted(ids)),
            " ".join(_ANSI.sub("", failures[ids[0]]).split())[:EXAMPLE_CHARS],
        )
        for found, ids in cases.items()
    ]
    return sorted(causes, key=lambda c: (-len(c.cases), c.signature))


def failures_of(result: SandboxResult, wanted: Iterable[str]) -> dict[str, str]:
    """The message of every wanted case that did not pass; a skipped case is no failure."""
    messages: dict[str, str] = {}
    for case in result.cases:
        if case.result in (TestResult.FAILED, TestResult.ERROR):
            for tc in case.tc_ids:
                messages.setdefault(tc, case.reason or NO_MESSAGE)
    by_tc = result.results_by_tc()
    out: dict[str, str] = {}
    for tc in wanted:
        got = by_tc.get(tc)
        if got in (TestResult.PASSED, TestResult.SKIPPED):
            continue
        out[tc] = messages.get(tc, NO_MESSAGE if got else NOT_RUN)
    return out


def cause_lines(failures: Mapping[str, str], limit: int = 3) -> Sequence[str]:
    return [c.line() for c in group_causes(failures)[:limit]]


__all__ = [
    "NOT_RUN",
    "Cause",
    "Signature",
    "cause_lines",
    "failures_of",
    "group_causes",
    "normalised",
    "signature",
]
