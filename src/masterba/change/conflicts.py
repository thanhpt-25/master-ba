"""What still says the opposite of an approved DR (spec 49 section 2).

Impact analysis follows trace links down from the items a DR names. A decision taken in a lower
document can contradict the item above it, and the test cases of that item: nothing below leads
there. One model call reads those items; code checks its quotes and adds the documents.
"""

import json
from collections.abc import Sequence
from typing import Any

from pydantic import Field

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.change.impact import Impact, ImpactEntry, order_documents
from masterba.change.reviser import dr_text
from masterba.llm import LLM
from masterba.models import DecisionRecord, payload_items
from masterba.models.base import FrozenModel
from masterba.models.entities import QuestionDraft
from masterba.models.enums import DocLanguage, DocType, DrTrigger, ItemStatus
from masterba.models.ids import doc_id_of
from masterba.trace_store import ProjectStore, latest_documents, query_impact

PROMPT_PATH = REPO_ROOT / "agents" / "conflict-checker.md"
TOOL_NAME = "submit_conflicts"
LINK_TYPE = "contradicts"
EXTRA = "conflicts"
MAX_CHARS = 60_000
_TESTS = frozenset({DocType.TEST_IT, DocType.TEST_ST, DocType.TEST_UT})
# What the customer asked for: a decision MasterBA took alone does not rewrite it.
_REQUIREMENTS = frozenset({DocType.BRD, DocType.SRS})


class Conflict(FrozenModel):
    item_id: str = Field(min_length=1)
    quote: str = Field(min_length=2)
    reason: str = Field(min_length=1)


class ConflictReport(FrozenModel):
    conflicts: list[Conflict] = Field(default_factory=list)


def _type_of(doc_id: str) -> DocType:
    return DocType(doc_id.split("-", 1)[1].rsplit("-", 1)[0])


def _decided_on(dr: DecisionRecord) -> list[str]:
    """The requirements and design items the DR names: a test case follows the design."""
    return [
        i
        for i in dr.impacted_items
        if not i.startswith("DOC-") or _type_of(doc_id_of(i)) not in _TESTS
    ]


def candidates(store: ProjectStore, dr: DecisionRecord, impact: Impact) -> dict[str, str]:
    """Item id -> JSON of the items above the DR and of the test cases that check them.

    Nearest first, at most `MAX_CHARS`; items of documents the DR revises anyway are left out.
    """
    active = {
        i.item_id: json.dumps(i.model_dump(mode="json"), ensure_ascii=False)
        for _, content in latest_documents(store)
        for i in payload_items(content)
        if i.status is ItemStatus.ACTIVE
    }
    above: dict[str, int] = {}
    for item in _decided_on(dr):
        for node in query_impact(store, item, "upstream"):
            above[node.node_id] = min(node.depth, above.get(node.node_id, node.depth))
    order = {n: (depth, 0) for n, depth in above.items()}
    for node_id, depth in above.items():
        for node in query_impact(store, node_id, "downstream"):
            checks = node.depth == 1 and node.node_id.startswith("DOC-")
            if checks and _type_of(doc_id_of(node.node_id)) in _TESTS:
                order[node.node_id] = min((depth, 1), order.get(node.node_id, (depth, 1)))
    out: dict[str, str] = {}
    room = MAX_CHARS
    for node_id in sorted(order, key=lambda n: (order[n], n)):
        text = active.get(node_id)
        if text is None or doc_id_of(node_id) in impact.documents or len(text) > room:
            continue
        room -= len(text)
        out[node_id] = text
    return out


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    return [s for v in value for s in _strings(v)] if isinstance(value, list) else []


def _flat(text: str) -> str:
    return "".join(text.split())


def find_conflicts(llm: LLM, dr: DecisionRecord, items: dict[str, str]) -> list[Conflict]:
    """One call; an item that was not shown or a quote it does not hold is dropped."""
    user = (
        f"<decision_record>\n{dr_text(dr)}\n</decision_record>\n\n"
        f"<items>\n{chr(10).join(items.values())}\n</items>"
    )
    report = llm.generate(
        system=load_system_prompt(PROMPT_PATH),
        user=user,
        output=ConflictReport,
        tool_name=TOOL_NAME,
    ).value
    return [
        c
        for c in report.conflicts
        if c.item_id in items
        and any(_flat(c.quote) in _flat(s) for s in _strings(json.loads(items[c.item_id])))
    ]


def split_conflicts(
    dr: DecisionRecord, found: Sequence[Conflict]
) -> tuple[list[Conflict], list[Conflict]]:
    """Those the DR corrects, and those only a person may settle."""
    if dr.trigger is not DrTrigger.DESIGN_GAP:
        return list(found), []
    ours = [c for c in found if _type_of(doc_id_of(c.item_id)) not in _REQUIREMENTS]
    return ours, [c for c in found if c not in ours]


def conflict_question(dr: DecisionRecord, found: Conflict, language: DocLanguage) -> QuestionDraft:
    """A person settles it: the requirement or the decision has to change."""
    if language is DocLanguage.JA:
        text = (
            f"{found.item_id} の「{found.quote}」は {dr.id} の決定と矛盾しています"
            f"（{found.reason}）。要件と決定のどちらを正としますか。"
        )
    else:
        text = (
            f'{found.item_id} says "{found.quote}", which contradicts the decision of {dr.id} '
            f"({found.reason}). Which one holds, the requirement or the decision?"
        )
    return QuestionDraft(text=text, refs=[found.item_id])


def with_conflicts(impact: Impact, found: Sequence[Conflict]) -> Impact:
    """The impact with the contradicting items and their documents, in V order."""
    entries = tuple(
        ImpactEntry(c.item_id, doc_id_of(c.item_id), 0, LINK_TYPE, "upstream") for c in found
    )
    docs = {*impact.documents, *(doc_id_of(c.item_id) for c in found)}
    return Impact((*impact.entries, *entries), order_documents(docs))


__all__ = [
    "Conflict",
    "ConflictReport",
    "candidates",
    "conflict_question",
    "find_conflicts",
    "split_conflicts",
    "with_conflicts",
]
