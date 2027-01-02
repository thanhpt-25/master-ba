"""The template-filler agent fills a document's template fields (spec 59 section 4).

One run of the project (`Team`, trigger `initial`) with one role: the request shows the set's
template fields and what the document says about each active item, the answer is checked by
code (section 4.3), a refused answer goes back once with the problems, and an accepted one is a
new version of the document. What the model could not find becomes a customer question
(spec 13) instead of an invented value; nothing is written when the answer is refused twice.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import Field, ValidationError

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.guard import scrub
from masterba.llm import LLM, LLMError, LLMOutputError
from masterba.models import Document, QuestionDraft, TemplateField
from masterba.models.base import FrozenModel
from masterba.models.enums import DocType, TeamRunStatus
from masterba.models.payloads import Payload, PayloadItem, payload_items
from masterba.questions.ledger import record_questions
from masterba.rendering.template import template_fields_of
from masterba.review.gates import initial_status
from masterba.team import RecordingLLM, Team
from masterba.template_values.check import Gap, active_items, check_values, missing_values
from masterba.trace_store import ProjectStore, add_document, get_config, get_document

PROMPT_PATH = REPO_ROOT / "agents" / "template-filler.md"
TOOL_NAME = "submit_template_values"
ROLE = "template-filler"
MAX_ATTEMPTS = 2
ITEM_VIEW_CHARS = 1500


class TemplateValue(FrozenModel):
    item: str = Field(min_length=1)
    key: str = Field(min_length=1)
    value: str


class TemplateQuestion(FrozenModel):
    item: str = Field(min_length=1)
    key: str = Field(min_length=1)
    text: str = Field(min_length=1)


class TemplateValues(FrozenModel):
    """The agent's tool input."""

    values: list[TemplateValue] = Field(default_factory=list)
    questions: list[TemplateQuestion] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class FillResult:
    document: str
    version: int  # the new version, or the version read when nothing was written
    written: bool
    run_id: str | None
    filled: int = 0
    questions: tuple[str, ...] = ()
    missing: tuple[Gap, ...] = ()
    message: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)


def _item_view(item: PayloadItem) -> str:
    data = item.model_dump(
        mode="json", exclude={"template_fields", "kb_citations", "status"}, exclude_none=True
    )
    text = json.dumps(data, ensure_ascii=False)
    return text if len(text) <= ITEM_VIEW_CHARS else text[:ITEM_VIEW_CHARS] + "…"


def request_text(
    doc_type: DocType,
    fields: Sequence[TemplateField],
    items: Sequence[PayloadItem],
    errors: Sequence[str] = (),
) -> str:
    field_lines = "\n".join(
        json.dumps(f.model_dump(mode="json"), ensure_ascii=False) for f in fields
    )
    item_lines = "\n".join(_item_view(i) for i in items)
    current = [
        {"item": i.item_id, "key": k, "value": v}
        for i in items
        for k, v in sorted(i.template_fields.items())
    ]
    text = (
        f"<document_type>{doc_type.value}</document_type>\n\n"
        f"<template_fields>\n{field_lines}\n</template_fields>\n\n"
        f"<items>\n{item_lines}\n</items>\n\n"
        f"<current_values>\n{json.dumps(current, ensure_ascii=False)}\n</current_values>"
    )
    if errors:
        listing = "\n".join(f"- {e}" for e in errors)
        text += (
            f"\n\nYour previous answer was rejected:\n{listing}\n"
            "Return a corrected, complete answer."
        )
    return text


def validate_values(
    answer: TemplateValues, fields: Sequence[TemplateField], items: Sequence[PayloadItem]
) -> list[str]:
    """Problems with the agent's answer (empty = accepted), section 4.3."""
    by_key = {f.key: f for f in fields}
    by_id = {i.item_id: i for i in items}
    seen: set[tuple[str, str]] = set()
    problems: list[str] = []

    def place(item: str, key: str, what: str) -> bool:
        if item not in by_id:
            problems.append(f"{what}: {item} is not an active item of the document")
            return False
        if key not in by_key:
            problems.append(f"{what}: {key} is not a template field")
            return False
        if (item, key) in seen:
            problems.append(f"{what}: {item} {key} is given more than once")
            return False
        seen.add((item, key))
        return True

    for value in answer.values:
        if place(value.item, value.key, "value") and (
            reason := check_values(by_key[value.key], value.value)
        ):
            problems.append(f"value {value.item} {value.key}: {reason}")
    for question in answer.questions:
        if place(question.item, question.key, "question") and not question.text.strip():
            problems.append(f"question {question.item} {question.key}: the text is empty")
    for item in items:
        for fld in fields:
            kept = item.template_fields.get(fld.key)
            has_kept = kept is not None and check_values(fld, kept) is None
            if fld.required and (item.item_id, fld.key) not in seen and not has_kept:
                problems.append(f"{item.item_id} {fld.key} is required: give a value or a question")
    return problems


def _next_document(doc: Document, store: ProjectStore) -> Document:
    version = doc.version + 1
    return doc.model_copy(
        update={
            "version": version,
            "content_ref": f"json/{doc.type.value.lower()}/{doc.id}.v{version}.json",
            "status": initial_status(store),
            "render_ref": None,
        }
    )


def _apply(content: Payload, answer: TemplateValues) -> tuple[Payload, int]:
    given: dict[str, dict[str, str]] = {}
    for value in answer.values:
        given.setdefault(value.item, {})[value.key] = value.value.strip()
    changed = 0
    items: list[PayloadItem] = []
    for item in payload_items(content):
        new = given.get(item.item_id)
        if new:
            merged = {**item.template_fields, **new}
            if merged != item.template_fields:
                changed += 1
                item = item.model_copy(update={"template_fields": merged})
        items.append(item)
    return content.model_copy(update={"items": items}), changed


def set_fields(templates_root: Path, store: ProjectStore, doc_type: DocType) -> list[TemplateField]:
    return list(template_fields_of(templates_root, get_config(store).company_id, doc_type))


def fill_document(
    store: ProjectStore,
    templates_root: Path,
    doc_id: str,
    llm: LLM,
) -> FillResult:
    """Fill the template fields of the latest version of `doc_id` (one run of the project)."""
    doc, content = get_document(store, doc_id)
    fields = set_fields(templates_root, store, doc.type)
    if not fields:
        raise ValueError(f"the project's template set has no template fields for {doc.type.value}")
    items = active_items(content)
    if not items:
        return FillResult(doc.id, doc.version, False, None, message="the document has no item")
    team = Team.open(store, doc.type, max_rounds=1, token_budget=None)
    model = RecordingLLM(llm, team, role=ROLE)
    system = load_system_prompt(PROMPT_PATH)
    errors: list[str] = []
    answer: TemplateValues | None = None
    for _ in range(MAX_ATTEMPTS):
        team.rounds += 1
        try:
            result = model.generate(
                system=system,
                user=request_text(doc.type, fields, items, errors),
                output=TemplateValues,
                tool_name=TOOL_NAME,
            )
        except (LLMOutputError, ValidationError) as exc:
            errors = [scrub(str(exc))]
            continue
        except LLMError as exc:
            team.escalations.append(f"the model could not be used: {scrub(str(exc))}")
            team.finish(TeamRunStatus.ESCALATED)
            return FillResult(doc.id, doc.version, False, team.run_id, message=team.escalations[-1])
        team.tokens_used += result.input_tokens + result.output_tokens
        errors = validate_values(result.value, fields, items)
        if not errors:
            answer = result.value
            break
    if answer is None:
        message = "the answer was refused twice: " + "; ".join(errors)
        team.escalations.append(message)
        team.finish(TeamRunStatus.ESCALATED)
        return FillResult(doc.id, doc.version, False, team.run_id, message=message)
    labels = {f.key: f.label for f in fields}
    drafts = [
        QuestionDraft(refs=[q.item], text=f"{labels[q.key]}: {q.text.strip()}")
        for q in answer.questions
    ]
    asked = record_questions(store, team.run_id, doc.type, drafts).ids if drafts else ()
    for question_id in asked:
        if question_id not in team.customer_questions:
            team.customer_questions.append(question_id)
    new_content, changed = _apply(content, answer)
    version, written = doc.version, False
    if changed:
        new_doc = _next_document(doc, store)
        add_document(store, new_doc, new_content)
        version, written = new_doc.version, True
    status = TeamRunStatus.WAITING_FOR_INPUT if asked else TeamRunStatus.DONE
    team.finish(status)
    return FillResult(
        doc.id,
        version,
        written,
        team.run_id,
        filled=sum(1 for v in answer.values if v.value.strip()),
        questions=tuple(asked),
        missing=tuple(missing_values(new_content, fields)),
        notes=tuple(answer.notes),
    )
