"""Diagrams of a design draft (シーケンス図, 画面遷移図, ER図, 画面イメージ) and their gate.

Spec 31 section 6. A diagram is data the writer returns next to its items; the gate checks only
what can be checked without drawing it: allowed kind, a Mermaid header, refs to the draft's own
items, and no Mermaid directive or interaction. A missing diagram is allowed.
"""

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Protocol

from pydantic import Field

from masterba.models import DocumentDiagram
from masterba.models.base import FrozenModel
from masterba.models.enums import DiagramKind, DocLanguage, DocType
from masterba.models.ids import ItemRef
from masterba.models.payloads import DIAGRAMS_BY_TYPE

MAX_DIAGRAMS = 20
MAX_SOURCE_CHARS = 6_000
HEADERS: dict[DiagramKind, tuple[str, ...]] = {
    DiagramKind.SEQUENCE: ("sequenceDiagram",),
    DiagramKind.SCREEN_FLOW: ("stateDiagram-v2", "flowchart"),
    DiagramKind.ER: ("erDiagram",),
    DiagramKind.SYSTEM: ("flowchart", "graph"),
    DiagramKind.FLOW: ("flowchart", "graph"),
}
SCREEN_KINDS = frozenset({DiagramKind.SCREEN_FLOW, DiagramKind.WIREFRAME})
FORBIDDEN = ("```", "%%{", "<script")


class DraftDiagram(FrozenModel):
    kind: DiagramKind
    title: str = Field(min_length=1)
    source: str = Field(min_length=1)
    refs: list[ItemRef] = Field(min_length=1)


def is_mermaid(kind: DiagramKind) -> bool:
    return kind is not DiagramKind.WIREFRAME


def _first_line(source: str) -> str:
    for line in source.splitlines():
        text = line.strip()
        if text and not text.startswith("%%"):
            return text
    return ""


def _source_problems(diagram: DraftDiagram) -> list[str]:
    problems: list[str] = []
    if len(diagram.source) > MAX_SOURCE_CHARS:
        problems.append(f"source is longer than {MAX_SOURCE_CHARS} characters")
    lowered = diagram.source.lower()
    for token in FORBIDDEN:
        if token in lowered:
            problems.append(f"source must not contain {token!r}")
    if not is_mermaid(diagram.kind):
        return problems
    if any(line.strip().startswith("click ") for line in diagram.source.splitlines()):
        problems.append("source must not contain a `click` line")
    first = _first_line(diagram.source)
    headers = HEADERS[diagram.kind]
    if not any(first == h or first.startswith(f"{h} ") for h in headers):
        problems.append(f"source must start with {' or '.join(headers)}")
    return problems


def validate_diagrams(
    diagrams: Sequence[DraftDiagram],
    doc_type: DocType,
    item_kinds: Mapping[str, str],
    *,
    language: DocLanguage | None,
    screen_kind: str | None = None,
) -> list[str]:
    """Gate for draft diagrams; `item_kinds` maps each item ref of the draft to its kind.

    `screen_kind` (Basic Design: `screen`) is the item kind a screen flow or wireframe must draw.
    """
    # Imported here: requirements_analyst imports the agents package.
    from masterba.agents.requirements_analyst import language_problem

    allowed = DIAGRAMS_BY_TYPE.get(doc_type, ())
    errors: list[str] = []
    if len(diagrams) > MAX_DIAGRAMS:
        errors.append(f"diagrams: more than {MAX_DIAGRAMS}")
    titles: dict[str, int] = {}
    for index, diagram in enumerate(diagrams, start=1):
        name = f"diagram {index} ({diagram.kind.value})"
        if diagram.kind not in allowed:
            kinds = ", ".join(k.value for k in allowed) or "none"
            errors.append(f"{name}: not a diagram of this document (allowed: {kinds})")
        key = " ".join(diagram.title.split()).lower()
        if key in titles:
            errors.append(f"{name}: title duplicates diagram {titles[key]}")
        titles.setdefault(key, index)
        unknown = [ref for ref in diagram.refs if ref not in item_kinds]
        if unknown:
            errors.append(f"{name}: {', '.join(unknown)} is not an item of the draft")
        if (
            screen_kind is not None
            and diagram.kind in SCREEN_KINDS
            and not any(item_kinds.get(ref) == screen_kind for ref in diagram.refs)
        ):
            errors.append(f"{name}: refs name no {screen_kind} item")
        errors.extend(f"{name}: {problem}" for problem in _source_problems(diagram))
        if language is not None and (problem := language_problem(diagram.title, language)):
            errors.append(f"{name}: title {problem}")
    return errors


def to_diagrams(diagrams: Sequence[DraftDiagram]) -> list[DocumentDiagram]:
    return [
        DocumentDiagram(kind=d.kind, title=d.title, source=d.source, refs=list(d.refs))
        for d in diagrams
    ]


def diagrams_view(diagrams: Sequence[DraftDiagram | DocumentDiagram]) -> str:
    """Lines for a draft view shown to QA or to the writer on a revision."""
    if not diagrams:
        return ""
    lines = ["Diagrams:"]
    for d in diagrams:
        lines.append(f"- [{d.kind.value}] {d.title} (draws {', '.join(d.refs)}):")
        lines.extend(f"    {line}" for line in d.source.splitlines())
    return "\n".join(lines)


class _Kinded(Protocol):
    @property
    def kind(self) -> Enum: ...


class _Draft(Protocol):
    @property
    def items(self) -> Sequence[_Kinded]: ...


def item_kinds(draft: _Draft, doc_id: str) -> dict[str, str]:
    """Each item ref of a draft (numbered from 1, as stored) to its kind."""
    return {f"{doc_id}#item.{n}": item.kind.value for n, item in enumerate(draft.items, start=1)}
