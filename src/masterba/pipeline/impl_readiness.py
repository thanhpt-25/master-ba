"""The design readiness review inside an implementation run (spec 47 section 4)."""

import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from masterba.impl.decision import GapDecision, decide_gaps, merged, refusal
from masterba.impl.ledger import RunLedger
from masterba.impl.readiness import (
    MANUAL,
    ManualCase,
    Readiness,
    ReadinessGap,
    checked,
    gap_escalations,
    review_design,
)
from masterba.impl.report import get_report
from masterba.impl.tiers import ModelPicker, Role
from masterba.llm import LLMOutputError
from masterba.models import TestCaseItem
from masterba.team import RecordingLLM, Team
from masterba.team.loop import unusable_answer
from masterba.team.models import MessageType, TaskStatus
from masterba.trace_store import ProjectStore, get_config

REVIEW_ATTEMPTS = 3
READER = Role.DESIGN_READER.value


def read_design(
    team: Team,
    ledger: RunLedger,
    picker: ModelPicker,
    *,
    design: str,
    cases: Sequence[TestCaseItem],
    conventions: str,
    decisions: Sequence[str],
    known: Collection[str],
    tokens_by_model: dict[str, int],
    tokens_by_role: dict[str, int],
) -> tuple[Readiness | None, list[str]]:
    """The review of the design with its gate; None with the reasons when there is no result."""
    ledger.at("readiness")
    task = team.add_task("design readiness", READER)
    team.set_status(task, TaskStatus.IN_PROGRESS)
    feedback: list[str] = []
    best: Readiness | None = None
    for _ in range(REVIEW_ATTEMPTS):
        team.set_budget(get_config(team.store).impl_token_budget)  # spec 55 section 4
        if team.budget_exhausted():
            return None, [f"token budget exhausted ({team.tokens_used}/{team.token_budget})"]
        team.begin_round()
        model, llm = picker.llm(Role.DESIGN_READER)
        review, unread = None, ""
        try:
            result = review_design(
                RecordingLLM(ledger.wrap(llm, READER, model), team),
                design=design,
                cases=cases,
                conventions=conventions,
                decisions=decisions,
                feedback=feedback,
            )
            spent, review = result.input_tokens + result.output_tokens, result.value
        except LLMOutputError as error:
            spent, unread = error.input_tokens + error.output_tokens, unusable_answer(error)
        team.charge(spent)
        tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
        tokens_by_role[READER] = tokens_by_role.get(READER, 0) + spent
        if review is None:
            feedback = [f"{unread}; call the tool with the full structure"]
            continue
        in_force = {d.partition(":")[0] for d in decisions}
        best, feedback = checked(review, known, cases, in_force)
        if not feedback:
            break
        ledger.refused(READER)
        team.post("gate", READER, MessageType.FEEDBACK, None, "; ".join(feedback)[:2000])
    ledger.at("plan")
    if best is None:
        return None, ["design readiness: the answer of the design reader could not be read"]
    team.set_status(task, TaskStatus.DONE)
    team.post(
        READER,
        "team",
        MessageType.DONE,
        None,
        "; ".join(
            [
                f"{len(best.gaps)} gap(s), {len(best.manual)} manual case(s)",
                *(g.line() for g in best.gaps),
                *(f"{m.test_id} manual ({m.kind}): {m.reason}" for m in best.manual),
            ]
        )[:4000],
    )
    return best, gap_escalations(best)


@dataclass(frozen=True)
class Settled:
    """What the decision agent made of the gaps."""

    decision: GapDecision | None = None  # its own decision on what no document fixes
    carried: tuple[ReadinessGap, ...] = ()  # decisions in force the documents do not follow


def settle(
    ledger: RunLedger,
    picker: ModelPicker,
    gaps: Sequence[ReadinessGap],
    *,
    documents: str,
    decisions: Sequence[str],
    known: Collection[str],
) -> tuple[Settled, str | None]:
    """The answers on all gaps, or why they may not stand; empty: none of them is a gap.

    For a contradiction the agent only says whether it is one: the decision was made before, so
    its own words are carried out and not the agent's (spec 49 section 2.2).
    """
    model, llm = picker.llm(Role.DECISION_AGENT)
    answer = decide_gaps(
        ledger.wrap(llm, Role.DECISION_AGENT.value, model),
        gaps=[g.line() for g in gaps],
        documents=documents,
        decisions=decisions,
    ).value
    by_number = {d.number: d for d in answer.decisions}
    kept: list[GapDecision] = []
    carried: list[ReadinessGap] = []
    problems: list[str] = []
    for number, gap in enumerate(gaps, start=1):
        decision = by_number.get(number)
        if decision is None:
            problems.append(f"the decision agent gave no decision on: {gap.line()}")
        elif decision.gap and gap.decision:
            carried.append(gap)
        elif decision.gap:
            problem = refusal(decision, known)
            if problem:
                problems.append(f"{problem}: {gap.line()}")
            kept.append(decision)
    if problems:
        return Settled(), "; ".join(problems)
    return Settled(merged(kept) if kept else None, tuple(carried)), None


def manual_cases(store: ProjectStore) -> list[ManualCase]:
    """The manual cases of the newest run that knows them."""
    for path in sorted((store.path / "runs").glob("RUN-????/checkpoint.json"), reverse=True):
        drafts = json.loads(path.read_text(encoding="utf-8")).get("drafts") or {}
        found = (drafts.get("progress") or {}).get("readiness")
        if found:
            return Readiness.model_validate(found).manual
    try:
        report = get_report(store)
    except FileNotFoundError:
        return []
    cases = [c for c in report.cases if c.result == MANUAL]
    return [ManualCase(test_id=c.test_id, reason=c.reason or MANUAL) for c in cases]


__all__ = ["Settled", "manual_cases", "read_design", "settle"]
