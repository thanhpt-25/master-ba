"""Design readiness: what the design lacks and which cases stay manual (spec 47 section 4).

A model reads the design against a fixed checklist; code decides what of its answer may stand.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Literal

from pydantic import Field

from masterba.agents.requirements_analyst import load_system_prompt
from masterba.impl.agents import PROMPTS
from masterba.impl.stops import READINESS_GAP
from masterba.llm import LLM, LLMResult
from masterba.models import TestCaseItem
from masterba.models.base import FrozenModel
from masterba.models.enums import Level

READINESS_TOOL = "submit_design_readiness"
MANUAL = "manual"  # the result of a manual case in a report
Check = Literal["first_account", "start_data", "error_contract", "environment", "contradiction"]
ManualKind = Literal["long_period", "backup_restore", "load", "earlier_data"]

CHECKS: dict[Check, str] = {
    "first_account": "first account of a role",
    "start_data": "start data of the test cases",
    "error_contract": "error contract",
    "environment": "environment value",
    "contradiction": "decision in force not carried out",
}
# What the text of a case must speak of to be manual: the kind alone is the model's word.
_MANUAL_WORDS: dict[ManualKind, re.Pattern[str]] = {
    "long_period": re.compile(
        r"稼働率|可用性|連続稼働|連続運転|24時間365日|\d+\s*(?:日間|週間|[かヶカ箇]月|年間)|"
        r"\buptime\b|\bavailability\b|\b\d+ (?:days|weeks|months|years)\b",
        re.IGNORECASE,
    ),
    "backup_restore": re.compile(
        r"バックアップ|リストア|復旧|復元|災害|\bbackups?\b|\brestor|\brecover|\bdisaster|"
        r"\bfailover\b|\bRTO\b|\bRPO\b",
        re.IGNORECASE,
    ),
    "load": re.compile(
        r"負荷|同時(?:接続|アクセス|利用|ログイン|実行)|性能|スループット|応答時間|レスポンス|"
        r"\bload\b|\bconcurrent|\bthroughput\b|\bperformance\b|\bresponse time|\bpeak\b",
        re.IGNORECASE,
    ),
    "earlier_data": re.compile(
        r"(?:導入|移行|改修|リリース|バージョンアップ)(?:の)?前|"
        r"\bbefore (?:the )?(?:introduction|migration|upgrade|release|go-live)\b",
        re.IGNORECASE,
    ),
}


class ReadinessGap(FrozenModel):
    check: Check
    text: str = Field(min_length=1)
    items: list[str] = Field(default_factory=list)
    decision: str | None = None  # the Decision Record a `contradiction` goes against (spec 49)

    def line(self) -> str:
        against = f"{self.decision}: " if self.decision else ""
        return f"{CHECKS[self.check]}: {against}{self.text} ({', '.join(self.items)})"


class ManualCase(FrozenModel):
    test_id: str
    kind: ManualKind | None = None  # None: read back from a report
    reason: str = Field(min_length=1)


class ReadinessReview(FrozenModel):
    """The answer of the design reader."""

    gaps: list[ReadinessGap]  # required: no list is no verdict (spec 51 section 2)
    manual: list[ManualCase] = Field(default_factory=list)


class Readiness(ReadinessReview):
    """What a run keeps of the review in its checkpoint."""

    settled: bool = False  # the gaps were answered: by a DR, or as no gaps

    @property
    def open_gaps(self) -> list[ReadinessGap]:
        return [] if self.settled else self.gaps

    def reasons(self) -> dict[str, str]:
        return {m.test_id: m.reason for m in self.manual}


def _case_text(case: TestCaseItem) -> str:
    return "\n".join([case.precondition, case.input, *case.steps, case.expected])


def case_view(case: TestCaseItem) -> str:
    steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
    return (
        f"{case.test_id} [{case.level.value}] verifies {', '.join(case.verifies)} | "
        f"precondition: {case.precondition} | input: {case.input} | steps: {steps} | "
        f"expected: {case.expected}"
    )


def _gap_problem(
    gap: ReadinessGap, known: Collection[str], in_force: Collection[str]
) -> str | None:
    if gap.check == "contradiction" and gap.decision not in in_force:
        return f"a contradiction names no decision in force: {gap.text[:200]}"
    unknown = [i for i in gap.items if i not in known]
    if unknown:
        return f"the gap names items that do not exist: {', '.join(unknown)}"
    return None if gap.items else f"a gap names no design item: {gap.text[:200]}"


def _manual_problem(item: ManualCase, cases: Mapping[str, TestCaseItem]) -> str | None:
    case = cases.get(item.test_id)
    if case is None:
        return f"{item.test_id} is not a test case"
    if case.level not in (Level.IT, Level.ST):
        return f"{item.test_id} is not an IT or ST case, so it cannot be manual"
    if item.kind == "earlier_data" and case.level is not Level.ST:
        return f"{item.test_id} is an IT case: its test can insert the earlier data itself"
    if item.kind is None or not _MANUAL_WORDS[item.kind].search(_case_text(case)):
        return f"{item.test_id} says nothing of {item.kind}, so it is not manual"
    return None


def checked(
    review: ReadinessReview,
    known: Collection[str],
    cases: Sequence[TestCaseItem],
    in_force: Collection[str] = (),
) -> tuple[Readiness, list[str]]:
    """What of the answer may stand, and why the rest may not."""
    by_id = {c.test_id: c for c in cases}
    problems: list[str] = []
    gaps: list[ReadinessGap] = []
    for gap in review.gaps:
        problem = _gap_problem(gap, known, in_force)
        if problem:
            problems.append(problem)
        # a gap with one wrong id among known ones still stands on the known ones
        items = [i for i in gap.items if i in known]
        against = gap.decision if gap.check == "contradiction" else None
        if items and (gap.check != "contradiction" or against in in_force):
            gaps.append(gap.model_copy(update={"items": items, "decision": against}))
    manual: dict[str, ManualCase] = {}
    for item in review.manual:
        problem = _manual_problem(item, by_id)
        if problem:
            problems.append(problem)
        else:
            manual.setdefault(item.test_id, item)
    return Readiness(gaps=gaps, manual=list(manual.values())), problems


def earlier_data(
    named: Mapping[str, str], cases: Mapping[str, TestCaseItem]
) -> tuple[list[ManualCase], list[str]]:
    """The cases the end-to-end writer calls manual that may stand, and why the others may not."""
    kept: list[ManualCase] = []
    problems: list[str] = []
    for test_id, reason in named.items():
        item = ManualCase(
            test_id=test_id, kind="earlier_data", reason=reason.strip() or "earlier data"
        )
        problem = _manual_problem(item, cases)
        if problem:
            problems.append(f"{problem}: write its test")
        else:
            kept.append(item)
    return kept, problems


def gap_escalations(readiness: Readiness) -> list[str]:
    return [f"{READINESS_GAP} {gap.line()}" for gap in readiness.open_gaps]


def with_manual(
    results: Mapping[str, Mapping[str, Any]], manual: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """The results of a run with its manual cases marked, for the report and the test specs."""
    out = {tc: dict(row) for tc, row in results.items()}
    out.update({tc: {"result": MANUAL, "reason": why} for tc, why in manual.items()})
    return out


def review_design(
    llm: LLM,
    *,
    design: str,
    cases: Sequence[TestCaseItem],
    conventions: str = "",
    decisions: Sequence[str] = (),
    feedback: Sequence[str] = (),
) -> LLMResult[ReadinessReview]:
    """Ask the design reader for the gaps and the manual cases."""
    shown = "\n".join(case_view(c) for c in cases if c.level in (Level.IT, Level.ST))
    user = (
        (f"## Stack conventions\n\n{conventions}\n\n" if conventions else "")
        + "## Decisions in force (newest first)\n\n"
        + ("\n".join(f"- {d}" for d in decisions) or "- (none)")
        + f"\n\n## Design\n\n{design}\n\n<test_cases>\n{shown}\n</test_cases>"
    )
    if feedback:
        user += "\n\n## Your previous answer failed these checks; fix every one\n\n" + "\n".join(
            f"- {f}" for f in feedback
        )
    return llm.generate(
        system=load_system_prompt(PROMPTS / "impl-readiness.md"),
        user=user,
        output=ReadinessReview,
        tool_name=READINESS_TOOL,
    )


__all__ = [
    "CHECKS",
    "MANUAL",
    "READINESS_TOOL",
    "ManualCase",
    "Readiness",
    "ReadinessGap",
    "ReadinessReview",
    "case_view",
    "checked",
    "gap_escalations",
    "review_design",
    "earlier_data",
    "with_manual",
]
