"""The template-analyst agent classifies the candidates (spec 58 section 6.2)."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.calibration.placeholders.classify import SECTION_LABELS, validate_classification
from masterba.calibration.placeholders.models import (
    Classification,
    PlaceholderCandidate,
    PlaceholderClass,
    TokenUse,
    cut,
)
from masterba.calibration.suggest import fields_view
from masterba.guard import GuardedLLM, Masker, scrub
from masterba.llm import LLM, LLMError, LLMOutputError
from masterba.models.enums import DocType
from masterba.models.payloads import SECTIONS_BY_TYPE
from masterba.rendering.bindings import HEADER_SOURCES

PROMPT_PATH = REPO_ROOT / "agents" / "template-analyst.md"
TOOL_NAME = "submit_placeholders"
MAX_ATTEMPTS = 2
MODEL_SAMPLE_CHARS = 120


@dataclass(frozen=True)
class ModelOutcome:
    classes: list[PlaceholderClass]
    used_model: bool
    message: str | None = None
    notes: list[str] = field(default_factory=list)
    tokens: TokenUse = field(default_factory=TokenUse)


def candidates_view(candidates: Sequence[PlaceholderCandidate]) -> str:
    """The candidates as JSON lines: structure only, samples cut short."""
    rows = [
        {
            "id": c.id,
            "location": c.location,
            "label": c.label,
            "sample": cut(c.sample, MODEL_SAMPLE_CHARS),
            "signals": [s.value for s in c.signals],
            "context": c.context,
        }
        for c in candidates
    ]
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)


def sections_view(doc_type: DocType) -> str:
    keys = SECTIONS_BY_TYPE.get(doc_type, ())
    if not keys:
        return "- (none)"
    return "\n".join(
        f"- section:{k.value} (usual headings: {', '.join(SECTION_LABELS.get(k, ()))})"
        for k in keys
    )


def _user(
    candidates: Sequence[PlaceholderCandidate],
    baseline: Sequence[PlaceholderClass],
    doc_type: DocType,
    errors: Sequence[str],
) -> str:
    code = json.dumps(
        [c.model_dump(mode="json", exclude_none=True) for c in baseline], ensure_ascii=False
    )
    message = (
        f"<document_type>{doc_type.value}</document_type>\n\n"
        f"<item_fields>\n{fields_view(doc_type)}\n</item_fields>\n\n"
        f"<document_sections>\n{sections_view(doc_type)}\n</document_sections>\n\n"
        f"<document_info_sources>\n{', '.join(sorted(HEADER_SOURCES))}\n"
        "</document_info_sources>\n\n"
        f"<candidates>\n{candidates_view(candidates)}\n</candidates>\n\n"
        f"<code_classification>\n{code}\n</code_classification>"
    )
    if errors:
        listing = "\n".join(f"- {e}" for e in errors)
        message += (
            f"\n\nYour previous classification was rejected:\n{listing}\n"
            "Return a corrected, complete classification."
        )
    return message


def classify_by_model(
    llm: LLM,
    candidates: Sequence[PlaceholderCandidate],
    baseline: Sequence[PlaceholderClass],
    doc_type: DocType,
) -> ModelOutcome:
    """The model's accepted classification, or the code's with a message saying why."""
    if not candidates:
        return ModelOutcome(list(baseline), False, "no candidate was found; no model call")
    system = load_system_prompt(PROMPT_PATH)
    guarded = GuardedLLM(llm, Masker())  # labels and samples are masked (spec 30 2.2)
    errors: list[str] = []
    spent = TokenUse()
    for _ in range(MAX_ATTEMPTS):
        try:
            result = guarded.generate(
                system=system,
                user=_user(candidates, baseline, doc_type, errors),
                output=Classification,
                tool_name=TOOL_NAME,
            )
        except (LLMOutputError, ValidationError) as exc:
            errors = [scrub(str(exc))]
            continue
        except LLMError as exc:
            message = f"the model could not be used: {scrub(str(exc))}"
            return ModelOutcome(list(baseline), False, message, tokens=spent)
        spent = TokenUse(
            input=spent.input + result.input_tokens,
            output=spent.output + result.output_tokens,
            cached=spent.cached + result.cached_tokens,
        )
        errors = validate_classification(result.value.classes, candidates, doc_type)
        if not errors:
            order = {c.id: n for n, c in enumerate(candidates)}
            classes = sorted(result.value.classes, key=lambda c: order[c.candidate])
            return ModelOutcome(classes, True, None, list(result.value.notes), spent)
    message = "the model's classification was rejected twice: " + "; ".join(errors)
    return ModelOutcome(list(baseline), False, message, tokens=spent)
