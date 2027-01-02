"""basic-design-agent: SRS -> Basic Design draft (spec 05 sections 2 and 4)."""

from collections.abc import Callable, Sequence
from typing import Any

from pydantic import Field, model_validator

from masterba.agents.depth import depth_view
from masterba.agents.diagrams import DraftDiagram, diagrams_view
from masterba.agents.focus import maybe_focus, refs_in
from masterba.agents.patch import PATCH_INSTRUCTION, PatchError, apply_items, keep, run_patch
from masterba.agents.requirements_analyst import (
    REPO_ROOT,
    language_problem,
    load_system_prompt,
)
from masterba.agents.salvage import first_draft, salvage_draft, supplement, tidy_prose
from masterba.agents.sections import DraftSection, sections_view
from masterba.llm import LLM, LLMResult
from masterba.llm.base import STABLE_END, mark_stable
from masterba.models import BrdContent, SrsContent, SrsItem
from masterba.models.base import FrozenModel
from masterba.models.enums import BasicDesignKind, DocLanguage, ItemStatus
from masterba.models.ids import ItemRef
from masterba.models.knowledge import KbCitation
from masterba.models.payloads import ItemFacet, ItemField

PROMPT_PATH = REPO_ROOT / "agents" / "basic-design.md"
TOOL_NAME = "submit_basic_design"
PATCH_TOOL_NAME = "submit_basic_design_patch"
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write every `name`, `description`, facet body, item field, section body, "
    "diagram title and answer text in Japanese (日本語), in the plain である style.",
    DocLanguage.EN: "Write every `name`, `description`, facet body, item field, section body, "
    "diagram title and answer text in English.",
}

_FULL_REVISION = (
    "Return a corrected, complete design. Put the answer to every tester question "
    "into the description of the item it concerns and also list it in `answers`."
)
_PATCH_REVISION = (
    f"{PATCH_INSTRUCTION} Put the answer to every tester question into the description of the item "
    "it concerns (a `replace`) and also list it in `answers`."
)


class DesignAnswer(FrozenModel):
    """The designer's reply to a tester question about one design item."""

    ref: ItemRef
    text: str = Field(min_length=1)


class DraftDesignItem(FrozenModel):
    kind: BasicDesignKind
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    realizes: list[ItemRef] = Field(min_length=1)
    facets: list[ItemFacet] = Field(default_factory=list)
    data_fields: list[ItemField] = Field(default_factory=list)
    kb_citations: list[KbCitation] = Field(default_factory=list)


class BasicDesignDraft(FrozenModel):
    items: list[DraftDesignItem] = Field(min_length=1)
    answers: list[DesignAnswer] = Field(default_factory=list)
    sections: list[DraftSection] = Field(default_factory=list)
    diagrams: list[DraftDiagram] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _salvage(cls, data: Any) -> Any:
        return salvage_draft(data, DraftDesignItem.model_fields.keys())


class DesignItemReplacement(FrozenModel):
    ref: ItemRef
    item: DraftDesignItem


class BasicDesignPatch(FrozenModel):
    """A revision (spec 38): changed, added and removed items; None keeps a list as it was."""

    replace: list[DesignItemReplacement] = Field(default_factory=list)
    add: list[DraftDesignItem] = Field(default_factory=list)
    remove: list[ItemRef] = Field(default_factory=list)
    answers: list[DesignAnswer] | None = None
    sections: list[DraftSection] | None = None
    diagrams: list[DraftDiagram] | None = None


def apply_basic_patch(
    previous: BasicDesignDraft, patch: BasicDesignPatch, doc_id: str
) -> BasicDesignDraft:
    """`previous` with `patch` applied; `PatchError` when it names an unknown item."""
    items = apply_items(
        previous.items, doc_id, [(r.ref, r.item) for r in patch.replace], patch.remove, patch.add
    )
    if not items:
        raise PatchError("the patch removes every item")
    return BasicDesignDraft(
        items=items,
        answers=keep(patch.answers, previous.answers),
        sections=keep(patch.sections, previous.sections),
        diagrams=keep(patch.diagrams, previous.diagrams),
    )


def active_srs_items(content: SrsContent) -> list[SrsItem]:
    return [i for i in content.items if i.status is ItemStatus.ACTIVE]


def srs_view(items: Sequence[SrsItem]) -> str:
    lines: list[str] = []
    for item in items:
        hint = f" | acceptance: {item.acceptance_hint}" if item.acceptance_hint else ""
        lines.append(f"{item.item_id} [{item.kind.value}] {item.statement}{hint}")
    return "\n".join(lines)


def brd_view(content: BrdContent) -> str:
    """The in-scope business requirements, as background for the designer (spec 33 section 4)."""
    return "\n".join(
        f"{i.requirement_id} {i.title}: {' '.join(i.description.split())}"
        for i in content.items
        if i.status is ItemStatus.ACTIVE and i.scope.value == "in"
    )


def design_refs(draft: BasicDesignDraft, doc_id: str) -> list[str]:
    return [f"{doc_id}#item.{n}" for n in range(1, len(draft.items) + 1)]


def design_view(draft: BasicDesignDraft, doc_id: str) -> str:
    lines: list[str] = []
    for ref, item in zip(design_refs(draft, doc_id), draft.items, strict=True):
        lines.append(
            f"{ref} [{item.kind.value}] {item.name}: {item.description} "
            f"(realizes {', '.join(item.realizes)})"
        )
        lines.extend(depth_view(item))
    if draft.answers:
        lines.append("Answers the designer gave to the tester:")
        lines.extend(f"- {a.ref}: {a.text}" for a in draft.answers)
    if draft.sections:
        lines.append(sections_view(draft.sections))
    if draft.diagrams:
        lines.append(diagrams_view(draft.diagrams))
    return "\n".join(lines)


def validate_design_draft(
    draft: BasicDesignDraft,
    srs_items: Sequence[SrsItem],
    doc_id: str,
    language: DocLanguage | None = None,
) -> list[str]:
    """Deterministic gate: realised SRS items exist, every SRS item is realised."""
    allowed = {i.item_id for i in srs_items}
    errors: list[str] = []
    realized: set[str] = set()
    seen: dict[tuple[str, str], int] = {}
    for index, item in enumerate(draft.items, start=1):
        for ref in item.realizes:
            if ref not in allowed:
                errors.append(f"item {index}: {ref} is not an active SRS item")
            realized.add(ref)
        key = (item.kind.value, " ".join(item.name.split()).lower())
        if key in seen:
            errors.append(f"item {index}: name duplicates item {seen[key]} of the same kind")
        seen.setdefault(key, index)
        if language is not None and (problem := language_problem(item.description, language)):
            errors.append(f"item {index}: description {problem}")
    valid_refs = set(design_refs(draft, doc_id))
    for index, answer in enumerate(draft.answers, start=1):
        if answer.ref not in valid_refs:
            errors.append(f"answer {index}: {answer.ref} is not an item of the design")
        if language is not None and (problem := language_problem(answer.text, language)):
            errors.append(f"answer {index}: text {problem}")
    missing = [i.item_id for i in srs_items if i.item_id not in realized]
    if missing:
        errors.append(f"SRS items not realised by any design item: {', '.join(missing)}")
    return errors


def system_prompt_for(language: DocLanguage, base: str | None = None) -> str:
    text = base if base is not None else load_system_prompt(PROMPT_PATH)
    return f"{text}\n\n## Output language\n\n{_LANGUAGE_INSTRUCTION[language]}"


def write_design(
    llm: LLM,
    srs_items: Sequence[SrsItem],
    language: DocLanguage,
    previous: BasicDesignDraft | None,
    feedback: Sequence[str],
    doc_id: str,
    system_prompt: str | None = None,
    *,
    references: str = "",
    upstream_sections: str = "",
    brd: str = "",
    patch: bool = False,
    part_size: int | None = None,
) -> LLMResult[BasicDesignDraft]:
    """One designer call: a first design, or a revision with the pending feedback."""

    def request(upstream: Sequence[SrsItem]) -> str:
        text = f"<srs>\n{srs_view(upstream)}\n</srs>"
        if brd:  # the business requirements behind the SRS (spec 33 section 4)
            text += f"\n\n<brd>\n{brd}\n</brd>"
        if upstream_sections:  # the SRS's 背景・目的 and 制約事項 (spec 19 part 2)
            text += f"\n\n{upstream_sections}"
        if references:  # the Reference_Block (spec 12); empty keeps the prompt unchanged
            text += f"\n\n{references}"
        return text

    user = request(srs_items)
    revision = ""
    if previous is not None:
        listing = "\n".join(f"- {f}" for f in feedback)
        ask_for = _PATCH_REVISION if patch else _FULL_REVISION
        shown = design_view(previous, doc_id)
        if patch:  # spec 43 section 2: only the items the feedback names in full
            shown = maybe_focus(shown, refs_in(feedback, doc_id))
        revision = (
            f"<previous_design>\n{shown}\n</previous_design>\n\n"
            f"The previous design was sent back for these reasons:\n{listing}\n{ask_for}"
        )
    user = mark_stable(user, revision)  # spec 71: the upstream and the block stay the same
    system = system_prompt_for(language, system_prompt)
    if previous is not None and patch:
        before = previous
        first = run_patch(
            lambda: llm.generate(
                system=system, user=user, output=BasicDesignPatch, tool_name=PATCH_TOOL_NAME
            ),
            lambda p: apply_basic_patch(before, p, doc_id),
        )
    elif previous is not None:
        first = llm.generate(system=system, user=user, output=BasicDesignDraft, tool_name=TOOL_NAME)
    else:  # spec 73 section 2: in parts when asked, or when one answer is cut
        by_id = {i.item_id: i for i in srs_items}
        first = first_draft(
            [i.item_id for i in srs_items],
            part_size,
            lambda: llm.generate(
                system=system, user=user, output=BasicDesignDraft, tool_name=TOOL_NAME
            ),
            lambda keys: llm.generate(
                system=system,
                user=mark_stable(request([by_id[k] for k in keys])),
                output=BasicDesignDraft,
                tool_name=TOOL_NAME,
            ),
            lambda draft, keys: llm.generate(
                system=system,
                user=_supplement_request(srs_items, draft, list(keys)),
                output=BasicDesignDraft,
                tool_name=TOOL_NAME,
            ),
            lambda a, b: a.model_copy(update={"items": [*a.items, *b.items]}),
        )

    def ask(draft: BasicDesignDraft, missing: list[str]) -> LLMResult[BasicDesignDraft]:
        return llm.generate(
            system=system,
            user=_supplement_request(srs_items, draft, missing),
            output=BasicDesignDraft,
            tool_name=TOOL_NAME,
        )

    return supplement(
        first,
        lambda d: uncovered_srs(d, srs_items),
        ask,
        lambda a, b: a.model_copy(update={"items": [*a.items, *b.items]}),
    )


def uncovered_srs(draft: BasicDesignDraft, srs_items: Sequence[SrsItem]) -> list[str]:
    realized = {ref for item in draft.items for ref in item.realizes}
    return [i.item_id for i in srs_items if i.item_id not in realized]


def _supplement_request(
    srs_items: Sequence[SrsItem], draft: BasicDesignDraft, missing: list[str]
) -> str:
    wanted = [i for i in srs_items if i.item_id in set(missing)]
    names = "\n".join(f"- [{i.kind.value}] {i.name}" for i in draft.items)
    return (
        f"{STABLE_END}\n\n<srs>\n{srs_view(wanted)}\n</srs>\n\n"
        f"These SRS items are not yet realised by the design written so far. Return ONLY the "
        f"design items that realise them (`realizes` must name them); leave `answers`, "
        f"`sections` and `diagrams` empty. Do not repeat items already written:\n{names}"
    )


def tidy_design_draft(
    draft: BasicDesignDraft,
    section_errors: Callable[[Sequence[DraftSection]], list[str]],
    diagram_errors: Callable[[Sequence[DraftDiagram]], list[str]],
) -> tuple[BasicDesignDraft, list[str]]:
    """The draft without the sections and diagrams that fail their gate (spec 36 section 2)."""
    return tidy_prose(draft, section_errors, diagram_errors)
