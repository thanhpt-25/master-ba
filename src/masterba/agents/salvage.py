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


def first_draft(
    keys: Sequence[str],
    part_size: int | None,
    whole: Callable[[], LLMResult[M]],
    first: Callable[[Sequence[str]], LLMResult[M]],
    more: Callable[[M, Sequence[str]], LLMResult[M]],
    merge: Callable[[M, M], M],
) -> LLMResult[M]:
    """A first draft in one answer, or in parts of the upstream `keys` (spec 73 section 2).

    With `part_size` the draft is written in parts of that many keys: `first` writes the
    draft for the first part (with its sections and diagrams), `more` the items of each later
    part beside what is written. Without it one `whole` answer is asked, and when that answer
    runs out of output tokens the draft is written in two halves instead. A part that is cut
    again is split in two, down to one key; a later part that fails leaves the draft as it is
    (the coverage gate then names what is missing, as after `supplement`).
    """
    spent = [0, 0]
    if part_size is None or len(keys) <= part_size:
        try:
            return whole()
        except LLMOutputError as exc:
            if not exc.cut or len(keys) < 2:
                raise
            spent = [exc.input_tokens, exc.output_tokens]
            part_size = (len(keys) + 1) // 2
    queue = [list(keys[i : i + part_size]) for i in range(0, len(keys), part_size)]
    draft: M | None = None
    cached = 0
    estimated = False
    while queue:
        part = queue.pop(0)
        try:
            result = first(part) if draft is None else more(draft, part)
        except LLMConfigError:
            raise
        except LLMOutputError as exc:
            spent[0] += exc.input_tokens
            spent[1] += exc.output_tokens
            if exc.cut and len(part) > 1:
                half = (len(part) + 1) // 2
                queue[:0] = [part[:half], part[half:]]
                continue
            if draft is None:
                raise LLMOutputError(
                    str(exc), *spent, cut=exc.cut, estimated=exc.estimated
                ) from exc
            continue
        except LLMError:
            if draft is None:
                raise
            continue
        spent[0] += result.input_tokens
        spent[1] += result.output_tokens
        cached += result.cached_tokens
        estimated = estimated or result.estimated
        draft = result.value if draft is None else merge(draft, result.value)
    assert draft is not None  # the queue held at least one part
    return LLMResult(draft, spent[0], spent[1], cached, estimated)
