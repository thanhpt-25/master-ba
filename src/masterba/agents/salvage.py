"""Repair of a designer draft that is usable but malformed (spec 36).

Three small helpers shared by the Basic and Detail Design writers:

- `salvage_draft`: a before-validator that moves a prose section written as an item to
  `sections`, lifts item-level `answers`, and drops keys an item does not define;
- `tidy_prose`: drops the sections and diagrams that fail their gate, with a note each;
- `supplement`: one extra designer call for the items the first answer left uncovered.
"""

from collections.abc import Callable, Collection, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from masterba.agents.diagrams import DraftDiagram
from masterba.agents.sections import DraftSection
from masterba.llm import LLMConfigError, LLMError, LLMOutputError, LLMResult

M = TypeVar("M", bound=BaseModel)
_SECTION_KEYS = ("key", "body", "sources")


def salvage_draft(data: Any, item_keys: Collection[str]) -> Any:
    """The raw designer output with the structure slips of spec 36 section 1 repaired."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return data
    items: list[Any] = []
    sections = list(data.get("sections") or [])
    answers = list(data.get("answers") or [])
    for entry in data["items"]:
        if not isinstance(entry, dict):
            items.append(entry)
            continue
        if entry.get("kind") == "section":
            if all(k in entry for k in _SECTION_KEYS):
                sections.append({k: entry[k] for k in _SECTION_KEYS})
            continue
        lifted = entry.get("answers")
        if isinstance(lifted, list):
            answers.extend(a for a in lifted if isinstance(a, dict) and {"ref", "text"} <= a.keys())
        items.append({k: v for k, v in entry.items() if k in item_keys})
    repaired = {**data, "items": items}
    if sections:
        repaired["sections"] = sections
    if answers:
        repaired["answers"] = answers
    return repaired


def tidy_prose(
    draft: M,
    section_errors: Callable[[Sequence[DraftSection]], list[str]],
    diagram_errors: Callable[[Sequence[DraftDiagram]], list[str]],
) -> tuple[M, list[str]]:
    """`draft` without the sections and diagrams that fail their own gate, and a note for each."""
    sections: list[DraftSection] = getattr(draft, "sections")  # noqa: B009
    diagrams: list[DraftDiagram] = getattr(draft, "diagrams")  # noqa: B009
    notes: list[str] = []
    kept_sections = []
    for section in sections:
        if problems := section_errors([section]):
            notes.append(f"section {section.key.value} dropped: {problems[0]}")
        else:
            kept_sections.append(section)
    kept_diagrams = []
    for diagram in diagrams:
        if problems := diagram_errors([diagram]):
            notes.append(f"diagram '{diagram.title}' dropped: {problems[0]}")
        else:
            kept_diagrams.append(diagram)
    if not notes:
        return draft, []
    return draft.model_copy(update={"sections": kept_sections, "diagrams": kept_diagrams}), notes


def supplement(
    first: LLMResult[M],
    uncovered: Callable[[M], list[str]],
    ask: Callable[[M, list[str]], LLMResult[M]],
    merge: Callable[[M, M], M],
) -> LLMResult[M]:
    """`first`, completed by one `ask` call when `uncovered` names items it left out.

    A failing supplement leaves the first draft as it was; the coverage gate then reports it.
    """
    missing = uncovered(first.value)
    if not missing:
        return first
    try:
        extra = ask(first.value, missing)
    except LLMConfigError:
        raise
    except LLMError as exc:
        lost_in, lost_out = (
            (exc.input_tokens, exc.output_tokens) if isinstance(exc, LLMOutputError) else (0, 0)
        )
        return LLMResult(first.value, first.input_tokens + lost_in, first.output_tokens + lost_out)
    return LLMResult(
        merge(first.value, extra.value),
        first.input_tokens + extra.input_tokens,
        first.output_tokens + extra.output_tokens,
    )
