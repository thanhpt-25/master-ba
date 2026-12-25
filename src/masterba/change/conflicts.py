"""What still says the opposite of an approved DR (spec 49 section 2).

Impact analysis follows trace links down from the items a DR names. A decision taken in a lower
document can contradict the item above it, and the test cases of that item: nothing below leads
there. One model call reads those items; code checks its quotes and adds the documents.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import Field

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.change.impact import Impact, ImpactEntry, order_documents
from masterba.change.reviser import dr_text
from masterba.llm import LLM, LLMResult
from masterba.models import DecisionRecord, Payload, payload_items
from masterba.models.base import FrozenModel
from masterba.models.entities import QuestionDraft
from masterba.models.enums import DocLanguage, DocType, DrTrigger, ItemStatus
from masterba.models.ids import TC_ID_PATTERN, doc_id_of
from masterba.trace_store import ProjectStore, latest_documents, query_impact

PROMPT_PATH = REPO_ROOT / "agents" / "conflict-checker.md"
TOOL_NAME = "submit_conflicts"
LINK_TYPE = "contradicts"
EXTRA = "conflicts"
MAX_CHARS = 60_000
EVIDENCE_CHARS = 30_000  # of statements given to a second reading
_TC = re.compile(TC_ID_PATTERN.strip("^$"))
_TESTS = frozenset({DocType.TEST_IT, DocType.TEST_ST, DocType.TEST_UT})
# What the customer asked for: a decision MasterBA took alone does not rewrite it.
_REQUIREMENTS = frozenset({DocType.BRD, DocType.SRS})


class Conflict(FrozenModel):
    item_id: str = Field(min_length=1)
    quote: str = Field(min_length=2)
    reason: str = Field(min_length=1)


class ConflictReport(FrozenModel):
    conflicts: list[Conflict]  # required: no list is no verdict (spec 51 section 2)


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
    order = _around(store, _above(store, _decided_on(dr)))
    ids = [n for n in order if doc_id_of(n) not in impact.documents or not n.startswith("DOC-")]
    return _fitting(_active(store), ids, MAX_CHARS)


def _active(store: ProjectStore) -> dict[str, str]:
    """Every active item as JSON, by its id."""
    return {
        i.item_id: json.dumps(i.model_dump(mode="json"), ensure_ascii=False)
        for _, content in latest_documents(store)
        for i in payload_items(content)
        if i.status is ItemStatus.ACTIVE
    }


def _above(store: ProjectStore, items: Sequence[str]) -> dict[str, int]:
    """The nodes above these items with their distance."""
    above: dict[str, int] = {}
    for item in items:
        for node in query_impact(store, item, "upstream"):
            above[node.node_id] = min(node.depth, above.get(node.node_id, node.depth))
    return above


def _around(store: ProjectStore, nodes: Mapping[str, int]) -> list[str]:
    """These nodes and the test cases that check one of them directly, nearest first."""
    order = {n: (depth, 0) for n, depth in nodes.items()}
    for node_id, depth in nodes.items():
        for node in query_impact(store, node_id, "downstream"):
            checks = node.depth == 1 and node.node_id.startswith("DOC-")
            if checks and _type_of(doc_id_of(node.node_id)) in _TESTS:
                order[node.node_id] = min((depth, 1), order.get(node.node_id, (depth, 1)))
    return sorted(order, key=lambda n: (order[n], n))


def _fitting(active: Mapping[str, str], ids: Iterable[str], room: int) -> dict[str, str]:
    out: dict[str, str] = {}
    for node_id in ids:
        text = active.get(node_id)
        if text is None or len(text) > room:
            continue
        room -= len(text)
        out[node_id] = text
    return out


def evidence(store: ProjectStore, items: Sequence[str], texts: Sequence[str]) -> str:
    """What a second reading of contradictions needs in full (spec 49 section 2.2).

    The test cases the texts name, then the items above the given ones and the cases that check
    them or the items themselves; one JSON object per line, at most `EVIDENCE_CHARS`.
    """
    active = _active(store)
    named = {m for t in texts for m in _TC.findall(t)}
    cases = [i for i, text in active.items() if json.loads(text).get("test_id") in named]
    near = _around(store, {**_above(store, items), **dict.fromkeys(items, 0)})
    rest = [i for i in near if i not in items]  # their own text is with the design
    return "\n".join(_fitting(active, dict.fromkeys([*cases, *rest]), EVIDENCE_CHARS).values())


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    return [s for v in value for s in _strings(v)] if isinstance(value, list) else []


def _flat(text: str) -> str:
    return "".join(text.split())


def find_conflicts(
    llm: LLM, dr: DecisionRecord, items: dict[str, str]
) -> LLMResult[ConflictReport]:
    """One call; an item that was not shown or a quote it does not hold is dropped."""
    user = (
        f"<decision_record>\n{dr_text(dr)}\n</decision_record>\n\n"
        f"<items>\n{chr(10).join(items.values())}\n</items>"
    )
    result = llm.generate(
        system=load_system_prompt(PROMPT_PATH),
        user=user,
        output=ConflictReport,
        tool_name=TOOL_NAME,
    )
    found = [
        c
        for c in result.value.conflicts
        if c.item_id in items
        and any(_flat(c.quote) in _flat(s) for s in _strings(json.loads(items[c.item_id])))
    ]
    return LLMResult(
        ConflictReport(conflicts=found),
        result.input_tokens,
        result.output_tokens,
        result.cached_tokens,
    )


def conflict_lines(found: Sequence[Conflict]) -> list[str]:
    """What the reviser and its reviewer are told about the conflicts of a document."""
    return [f'{c.item_id} still says "{c.quote}": {c.reason}' for c in found]


def remaining(content: Payload, found: Sequence[Conflict]) -> list[Conflict]:
    """The conflicts whose quote the document still holds in the same active item."""
    items = {i.item_id: i for i in payload_items(content) if i.status is ItemStatus.ACTIVE}
    return [
        c
        for c in found
        if c.item_id in items
        and any(_flat(c.quote) in _flat(s) for s in _strings(items[c.item_id].model_dump()))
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
    "conflict_lines",
    "conflict_question",
    "evidence",
    "find_conflicts",
    "remaining",
    "split_conflicts",
    "with_conflicts",
]
