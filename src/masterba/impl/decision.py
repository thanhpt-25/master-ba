"""The decision agent: a gap in the design settled as a Decision Record (spec 45 section 2).

The model proposes; code decides what may stand. Everything that keeps the team safe is checked
here, deterministically: which escalations may reach the agent (section 4), that a decision never
loosens a guarded rule nor removes anything (fail closed), that it names known items, and how
many the run may make.
"""

import re
from collections.abc import Collection, Sequence
from typing import Literal

from pydantic import Field

from masterba.agents.requirements_analyst import load_system_prompt
from masterba.impl.agents import PROMPTS
from masterba.impl.stops import outside
from masterba.llm import LLM, LLMResult
from masterba.models.base import FrozenModel

DECISION_TOOL = "submit_gap_decision"
DECISIONS_TOOL = "submit_gap_decisions"
DECISION_AGENT = "masterba:decision-agent"
Topic = Literal["access", "money", "personal_data", "working_hours"]
GUARDED: tuple[Topic, ...] = ("access", "money", "personal_data", "working_hours")

# Words that make a decision touch a guarded topic whatever the agent says it touches.
_TOPIC_WORDS: dict[Topic, re.Pattern[str]] = {
    "access": re.compile(
        r"\brole|permission|authori[sz]|access|privilege|admin|scope|sign[- ]?in|log[- ]?in|"
        r"権限|ロール|認可|アクセス|管理者|ログイン",
        re.IGNORECASE,
    ),
    "money": re.compile(
        r"amount|price|payment|salary|wage|金額|価格|支払|給与|単価", re.IGNORECASE
    ),
    "personal_data": re.compile(
        r"personal data|\bpii\b|my ?number|address|phone|個人情報|マイナンバー|住所|電話",
        re.IGNORECASE,
    ),
    "working_hours": re.compile(
        r"working hours|business hours|work hours|勤務時間|業務時間|就業時間|営業時間",
        re.IGNORECASE,
    ),
}


class GapDecision(FrozenModel):
    """The agent's answer: is the stop a design gap, and if so what the design now says."""

    gap: bool
    description: str = ""
    decision: str = ""
    rationale: str = Field(min_length=1)
    items: list[str] = Field(default_factory=list)
    topics: list[Topic] = Field(default_factory=list)
    effect: Literal["stricter", "equal", "looser"] = "equal"
    removes: bool = False


class NumberedDecision(GapDecision):
    number: int = Field(ge=1)


class GapDecisions(FrozenModel):
    """The agent's answer on the gaps of a readiness review, one decision per gap."""

    decisions: list[NumberedDecision] = Field(default_factory=list)


def merged(decisions: Sequence[GapDecision]) -> GapDecision:
    """One decision that holds all of these, each checked on its own before."""
    if len(decisions) == 1:
        return decisions[0]

    def numbered(texts: Sequence[str]) -> str:
        return "\n".join(f"{n}. {t.strip()}" for n, t in enumerate(texts, start=1))

    return GapDecision(
        gap=True,
        description=numbered([d.description for d in decisions]),
        decision=numbered([d.decision for d in decisions]),
        rationale=numbered([d.rationale for d in decisions]),
        items=list(dict.fromkeys(i for d in decisions for i in d.items)),
        topics=list(dict.fromkeys(t for d in decisions for t in d.topics)),
    )


def settleable(escalations: Sequence[str]) -> bool:
    """True when every reason of the stop may be a design gap (none of section 4)."""
    return bool(escalations) and not outside(escalations)


def touched_topics(decision: GapDecision) -> set[Topic]:
    """The guarded topics the agent names, plus those its texts speak of."""
    text = f"{decision.description}\n{decision.decision}"
    found: set[Topic] = set(decision.topics)
    found |= {topic for topic, words in _TOPIC_WORDS.items() if words.search(text)}
    return found


def refusal(decision: GapDecision, known: Collection[str]) -> str | None:
    """Why the decision may not stand (fail closed), or None when it may."""
    if not decision.gap:
        return f"the decision agent sees no design gap: {decision.rationale}"
    if not decision.description.strip() or not decision.decision.strip():
        return "the decision agent gave no description or no decision"
    if decision.removes:
        return "the decision would remove a requirement, a screen or a test case"
    guarded = sorted(touched_topics(decision))
    if guarded and decision.effect == "looser":
        return f"the decision would loosen a guarded rule ({', '.join(guarded)})"
    if not decision.items:
        return "the decision names no design item or requirement"
    unknown = [i for i in decision.items if i not in known]
    if unknown:
        return f"the decision names items that do not exist: {', '.join(unknown)}"
    return None


def decide_gap(
    llm: LLM,
    *,
    escalations: Sequence[str],
    documents: str,
    decisions: Sequence[str],
) -> LLMResult[GapDecision]:
    """Ask the decision agent about the escalations of a run."""
    system = load_system_prompt(PROMPTS / "impl-decision.md")
    reasons = "\n".join(f"- {e}" for e in escalations)
    in_force = "\n".join(f"- {d}" for d in decisions) or "- (none)"
    user = (
        f"## Why the run stopped\n\n{reasons}\n\n"
        f"## Decisions in force (newest first)\n\n{in_force}\n\n"
        f"## Documents\n\n{documents}"
    )
    return llm.generate(system=system, user=user, output=GapDecision, tool_name=DECISION_TOOL)


def decide_gaps(
    llm: LLM, *, gaps: Sequence[str], documents: str, decisions: Sequence[str]
) -> LLMResult[GapDecisions]:
    """Ask the decision agent about all gaps of a readiness review at once (spec 47 section 4)."""
    listed = "\n".join(f"{n}. {g}" for n, g in enumerate(gaps, start=1))
    in_force = "\n".join(f"- {d}" for d in decisions) or "- (none)"
    user = (
        f"## Gaps found before the build\n\n{listed}\n\n"
        f"## Decisions in force (newest first)\n\n{in_force}\n\n"
        f"## Documents\n\n{documents}"
    )
    return llm.generate(
        system=load_system_prompt(PROMPTS / "impl-decision.md"),
        user=user,
        output=GapDecisions,
        tool_name=DECISIONS_TOOL,
    )


__all__ = [
    "DECISIONS_TOOL",
    "GapDecisions",
    "NumberedDecision",
    "decide_gaps",
    "merged",
    "DECISION_AGENT",
    "DECISION_TOOL",
    "GUARDED",
    "GapDecision",
    "decide_gap",
    "refusal",
    "settleable",
    "touched_topics",
]
