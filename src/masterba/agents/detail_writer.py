"""detail-design-agent: Basic Design -> Detail Design draft (spec 06 sections 2 and 4)."""

from collections.abc import Callable, Sequence
from typing import Any

from pydantic import Field, model_validator

from masterba.agents.depth import depth_view
from masterba.agents.design_writer import DesignAnswer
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
from masterba.models import BasicDesignContent, BasicDesignItem
from masterba.models.base import FrozenModel
from masterba.models.enums import DetailDesignKind, DocLanguage, ItemStatus
from masterba.models.ids import ItemRef
from masterba.models.knowledge import KbCitation
from masterba.models.payloads import ItemFacet, ItemField

PROMPT_PATH = REPO_ROOT / "agents" / "detail-design.md"
TOOL_NAME = "submit_detail_design"
PATCH_TOOL_NAME = "submit_detail_design_patch"
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write every `name`, `spec`, facet body, item field, section body, diagram "
    "title and answer text in Japanese (日本語), in the plain である style.",
    DocLanguage.EN: "Write every `name`, `spec`, facet body, item field, section body, diagram "
    "title and answer text in English.",
}

_FULL_REVISION = (
    "Return a corrected, complete detail design. Put the answer to every tester "
    "question into the spec of the item it concerns and also list it in `answers`."
)
_PATCH_REVISION = (
    f"{PATCH_INSTRUCTION} Put the answer to every tester question into the spec of the item "
    "it concerns (a `replace`) and also list it in `answers`."
)


class DraftDetailItem(FrozenModel):
    kind: DetailDesignKind
    name: str = Field(min_length=1)
    spec: str = Field(min_length=1)
    refines: list[ItemRef] = Field(min_length=1)
    facets: list[ItemFacet] = Field(default_factory=list)
    data_fields: list[ItemField] = Field(default_factory=list)
    kb_citations: list[KbCitation] = Field(default_factory=list)


class DetailDesignDraft(FrozenModel):
    items: list[DraftDetailItem] = Field(min_length=1)
    answers: list[DesignAnswer] = Field(default_factory=list)
    sections: list[DraftSection] = Field(default_factory=list)
    diagrams: list[DraftDiagram] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _salvage(cls, data: Any) -> Any:
        return salvage_draft(data, DraftDetailItem.model_fields.keys())


class DetailItemReplacement(FrozenModel):
    ref: ItemRef
    item: DraftDetailItem


class DetailDesignPatch(FrozenModel):
    """A revision (spec 38): changed, added and removed items; None keeps a list as it was."""

    replace: list[DetailItemReplacement] = Field(default_factory=list)
    add: list[DraftDetailItem] = Field(default_factory=list)
    remove: list[ItemRef] = Field(default_factory=list)
    answers: list[DesignAnswer] | None = None
    sections: list[DraftSection] | None = None
    diagrams: list[DraftDiagram] | None = None


def apply_detail_patch(
    previous: DetailDesignDraft, patch: DetailDesignPatch, doc_id: str
) -> DetailDesignDraft:
    """`previous` with `patch` applied; `PatchError` when it names an unknown item."""
    items = apply_items(
        previous.items, doc_id, [(r.ref, r.item) for r in patch.replace], patch.remove, patch.add
    )
    if not items:
        raise PatchError("the patch removes every item")
    return DetailDesignDraft(
        items=items,
        answers=keep(patch.answers, previous.answers),
        sections=keep(patch.sections, previous.sections),
        diagrams=keep(patch.diagrams, previous.diagrams),
    )


def active_basic_items(content: BasicDesignContent) -> list[BasicDesignItem]:
    return [i for i in content.items if i.status is ItemStatus.ACTIVE]


def basic_view(items: Sequence[BasicDesignItem]) -> str:
    """Each Basic Design item with its facets and item fields (spec 33 section 4)."""
    lines: list[str] = []
    for i in items:
        lines.append(f"{i.item_id} [{i.kind.value}] {i.name}: {i.description}")
        lines.extend(depth_view(i))
    return "\n".join(lines)


def detail_refs(draft: DetailDesignDraft, doc_id: str) -> list[str]:
    return [f"{doc_id}#item.{n}" for n in range(1, len(draft.items) + 1)]


def detail_view(draft: DetailDesignDraft, doc_id: str) -> str:
    lines: list[str] = []
    for ref, item in zip(detail_refs(draft, doc_id), draft.items, strict=True):
        lines.append(
            f"{ref} [{item.kind.value}] {item.name}: {item.spec} "
            f"(refines {', '.join(item.refines)})"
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


def validate_detail_draft(
    draft: DetailDesignDraft,
    basic_items: Sequence[BasicDesignItem],
    doc_id: str,
    language: DocLanguage | None = None,
) -> list[str]:
    """Deterministic gate: refined items exist, every Basic Design item is refined."""
    allowed = {i.item_id for i in basic_items}
    errors: list[str] = []
    refined: set[str] = set()
    seen: dict[tuple[str, str], int] = {}
    for index, item in enumerate(draft.items, start=1):
        for ref in item.refines:
            if ref not in allowed:
                errors.append(f"item {index}: {ref} is not an active Basic Design item")
            refined.add(ref)
        key = (item.kind.value, " ".join(item.name.split()).lower())
        if key in seen:
            errors.append(f"item {index}: name duplicates item {seen[key]} of the same kind")
        seen.setdefault(key, index)
        if language is not None and (problem := language_problem(item.spec, language)):
            errors.append(f"item {index}: spec {problem}")
    valid_refs = set(detail_refs(draft, doc_id))
    for index, answer in enumerate(draft.answers, start=1):
        if answer.ref not in valid_refs:
            errors.append(f"answer {index}: {answer.ref} is not an item of the detail design")
        if language is not None and (problem := language_problem(answer.text, language)):
            errors.append(f"answer {index}: text {problem}")
    missing = [i.item_id for i in basic_items if i.item_id not in refined]
    if missing:
        errors.append(f"Basic Design items not refined by any detail item: {', '.join(missing)}")
    return errors


def system_prompt_for(language: DocLanguage, base: str | None = None) -> str:
    text = base if base is not None else load_system_prompt(PROMPT_PATH)
    return f"{text}\n\n## Output language\n\n{_LANGUAGE_INSTRUCTION[language]}"


def write_detail(
    llm: LLM,
    basic_items: Sequence[BasicDesignItem],
    language: DocLanguage,
    previous: DetailDesignDraft | None,
    feedback: Sequence[str],
    doc_id: str,
    system_prompt: str | None = None,
    *,
    references: str = "",
    upstream_sections: str = "",
    srs: str = "",
    patch: bool = False,
    part_size: int | None = None,
) -> LLMResult[DetailDesignDraft]:
    """One designer call: a first detail design, or a revision with the pending feedback."""

    def request(upstream: Sequence[BasicDesignItem]) -> str:
        text = f"<basic_design>\n{basic_view(upstream)}\n</basic_design>"
        if srs:  # acceptance criteria and non-functional constraints (spec 33 section 4)
            text += f"\n\n<srs>\n{srs}\n</srs>"
        if upstream_sections:  # the sections of the Basic Design (spec 19 part 2)
            text += f"\n\n{upstream_sections}"
        if references:  # the Reference_Block (spec 12); empty keeps the prompt unchanged
            text += f"\n\n{references}"
        return text

    user = request(basic_items)
    revision = ""
    if previous is not None:
        listing = "\n".join(f"- {f}" for f in feedback)
        ask_for = _PATCH_REVISION if patch else _FULL_REVISION
        shown = detail_view(previous, doc_id)
        if patch:  # spec 43 section 2: only the items the feedback names in full
            shown = maybe_focus(shown, refs_in(feedback, doc_id))
        revision = (
            f"<previous_design>\n{shown}\n</previous_design>\n\n"
            f"The previous detail design was sent back for these reasons:\n{listing}\n{ask_for}"
        )
    user = mark_stable(user, revision)  # spec 71: the upstream and the block stay the same
    system = system_prompt_for(language, system_prompt)
    if previous is not None and patch:
        before = previous
        first = run_patch(
            lambda: llm.generate(
                system=system, user=user, output=DetailDesignPatch, tool_name=PATCH_TOOL_NAME
            ),
            lambda p: apply_detail_patch(before, p, doc_id),
        )
    elif previous is not None:
        first = llm.generate(
            system=system, user=user, output=DetailDesignDraft, tool_name=TOOL_NAME
        )
    else:  # spec 73 section 2: in parts when asked, or when one answer is cut
        by_id = {i.item_id: i for i in basic_items}
        first = first_draft(
            [i.item_id for i in basic_items],
            part_size,
            lambda: llm.generate(
                system=system, user=user, output=DetailDesignDraft, tool_name=TOOL_NAME
            ),
            lambda keys: llm.generate(
                system=system,
                user=mark_stable(request([by_id[k] for k in keys])),
                output=DetailDesignDraft,
                tool_name=TOOL_NAME,
            ),
            lambda draft, keys: llm.generate(
                system=system,
                user=_supplement_request(basic_items, draft, list(keys)),
                output=DetailDesignDraft,
                tool_name=TOOL_NAME,
            ),
            lambda a, b: a.model_copy(update={"items": [*a.items, *b.items]}),
        )

    def ask(draft: DetailDesignDraft, missing: list[str]) -> LLMResult[DetailDesignDraft]:
        return llm.generate(
            system=system,
            user=_supplement_request(basic_items, draft, missing),
            output=DetailDesignDraft,
            tool_name=TOOL_NAME,
        )

    return supplement(
        first,
        lambda d: unrefined_basic(d, basic_items),
        ask,
        lambda a, b: a.model_copy(update={"items": [*a.items, *b.items]}),
    )


def unrefined_basic(draft: DetailDesignDraft, basic_items: Sequence[BasicDesignItem]) -> list[str]:
    refined = {ref for item in draft.items for ref in item.refines}
    return [i.item_id for i in basic_items if i.item_id not in refined]


def _supplement_request(
    basic_items: Sequence[BasicDesignItem], draft: DetailDesignDraft, missing: list[str]
) -> str:
    wanted = [i for i in basic_items if i.item_id in set(missing)]
    names = "\n".join(f"- [{i.kind.value}] {i.name}" for i in draft.items)
    return (
        f"{STABLE_END}\n\n<basic_design>\n{basic_view(wanted)}\n</basic_design>\n\n"
        f"These Basic Design items are not yet refined by the detail design written so far. "
        f"Return ONLY the detail items that refine them (`refines` must name them); leave "
        f"`answers`, `sections` and `diagrams` empty. Do not repeat items already written:\n{names}"
    )


def tidy_detail_draft(
    draft: DetailDesignDraft,
    section_errors: Callable[[Sequence[DraftSection]], list[str]],
    diagram_errors: Callable[[Sequence[DraftDiagram]], list[str]],
) -> tuple[DetailDesignDraft, list[str]]:
    """The draft without the sections and diagrams that fail their gate (spec 36 section 2)."""
    return tidy_prose(draft, section_errors, diagram_errors)
