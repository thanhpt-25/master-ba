"""A Markdown template drafted from a sample document (spec 62). Nothing is written here.

Code reads the sample line by line: headings stay, a heading that names a section of the type
gets `{{section <key>}}` for its body, a table whose header names item fields becomes a rows
block over the items (revision columns: over `$revisions`), a document-info line (`作成者: 山田`,
`| 文書番号 | DOC-1 |`) gets its header source, and every other line of content is dropped and
counted: it is the sample's own text, not the template's. With a model, the
markdown-calibrator agent may improve the draft (keep fixed text, name columns code missed);
its answer is used only when `parse_markdown_template` accepts it.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import Field, ValidationError

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.calibration.heuristic import (
    doc_info_source,
    fields_for,
    is_numbering,
    match_field,
    normalise,
    revision_field,
)
from masterba.calibration.placeholders.classify import section_of
from masterba.calibration.placeholders.models import TokenUse
from masterba.calibration.profile import CalibrationError
from masterba.guard import GuardedLLM, Masker, find_injections, scrub, summary
from masterba.llm import LLM, LLMError, LLMOutputError
from masterba.models import TemplateField
from masterba.models.base import FrozenModel
from masterba.models.enums import DocType
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.md_template import MAX_TEMPLATE_BYTES, parse_markdown_template

PROMPT_PATH = REPO_ROOT / "agents" / "markdown-calibrator.md"
TOOL_NAME = "submit_markdown_template"
MAX_ATTEMPTS = 2
MODEL_SAMPLE_CHARS = 30_000

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_INFO_LINE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?([^:：|*]{1,20}?)(?:\*\*)?\s*[:：]\s*(.+?)\s*$")


class MarkdownDraft(FrozenModel):
    """The agent's tool input."""

    template: str = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class MarkdownCalibration:
    template: str
    by: str  # "code" or "model"
    kinds: tuple[str, ...]
    tables: tuple[str, ...] = ()  # how each table of the sample was read
    dropped: int = 0  # lines of the sample's own content left out
    message: str | None = None
    notes: tuple[str, ...] = ()
    injections: tuple[str, ...] = ()
    tokens: TokenUse = field(default_factory=TokenUse)


def _cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [c.strip() for c in text.split("|")]


def _is_table_line(line: str) -> bool:
    return line.strip().startswith("|")


class _Draft:
    def __init__(self, doc_type: DocType, template_fields: Sequence[TemplateField]) -> None:
        self.doc_type = doc_type
        self.fields = fields_for(doc_type)
        self.by_label = {normalise(f.label): f"template:{f.key}" for f in template_fields}
        self.out: list[str] = []
        self.tables: list[str] = []
        self.dropped = 0
        self.skip_level: int | None = None  # inside a section's body

    def column(self, label: str, used: set[str]) -> str | None:
        if (template := self.by_label.get(normalise(label))) is not None:
            return template
        found = match_field(label, self.fields - used)
        if found is not None:
            used.add(found)
        return found

    def table(self, header: list[str], rows: int) -> None:
        revision = [revision_field(h) for h in header]
        if sum(1 for r in revision if r) >= 3:
            line = "| " + " | ".join(f"{{{{{r}}}}}" if r else "" for r in revision) + " |"
            self.rows("$revisions", header, line)
            self.tables.append(f"{' / '.join(header)}: revisions")
            return
        used: set[str] = set()
        mapped: list[str | None] = []
        for label in header:
            mapped.append(None if is_numbering(label) else self.column(label, used))
        if sum(1 for m in mapped if m and not m.startswith("template:")) >= 1:
            cells = [
                "{{$code}}" if is_numbering(h) and not m else (f"{{{{{m}}}}}" if m else "")
                for h, m in zip(header, mapped, strict=True)
            ]
            self.rows("items", header, "| " + " | ".join(cells) + " |")
            names = [m or "-" for m in mapped]
            self.tables.append(f"{' / '.join(header)}: items ({', '.join(names)})")
            self.dropped += rows
            return
        self.tables.append(f"{' / '.join(header)}: kept as text")

    def rows(self, source: str, header: list[str], row: str) -> None:
        self.out += [
            f"<!-- rows {source} -->",
            "| " + " | ".join(header) + " |",
            "|" + "---|" * len(header),
            row,
            "<!-- /rows -->",
        ]

    def info_row(self, line: str) -> str | None:
        cells = _cells(line)
        if len(cells) == 2 and (source := doc_info_source(cells[0])):
            return f"| {cells[0]} | {{{{{source}}}}} |"
        return None

    def info_line(self, line: str) -> str | None:
        match = _INFO_LINE.match(line)
        if match and (source := doc_info_source(match[1])):
            return f"{line[: match.start(2)]}{{{{{source}}}}}"
        return None


def draft_by_code(
    text: str, doc_type: DocType, template_fields: Sequence[TemplateField] = ()
) -> MarkdownCalibration:
    """The template code reads from a sample, and how it read it."""
    draft = _Draft(doc_type, template_fields)
    lines = text.replace("\r\n", "\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        heading = _HEADING.match(line)
        if heading is not None:
            level = len(heading[1])
            if draft.skip_level is not None and level > draft.skip_level:
                draft.dropped += 1
                continue
            draft.skip_level = None
            draft.out.append(line)
            key = section_of(heading[2], doc_type)
            if key is not None:
                draft.out += ["", f"{{{{section {key.value}}}}}"]
                draft.skip_level = level
            continue
        if draft.skip_level is not None:
            draft.dropped += bool(line.strip())
            continue
        if _is_table_line(line) and index < len(lines) and _SEPARATOR.match(lines[index]):
            header = _cells(line)
            separator = lines[index]
            body: list[str] = []
            index += 1
            while index < len(lines) and _is_table_line(lines[index]):
                body.append(lines[index])
                index += 1
            pairs = [draft.info_row(row) for row in body]
            if body and all(pairs) and len(header) == 2:
                draft.out += [line, separator, *(i or "" for i in pairs)]
                draft.tables.append(f"{' / '.join(header)}: document information")
                continue
            before = len(draft.out)
            draft.table(header, len(body))
            if len(draft.out) == before:  # kept as text: the layout stays, the rows go
                empty = "|" + " |" * len(header)
                draft.out += [line, separator, *([empty] if body else [])]
                draft.dropped += len(body)
            continue
        if not line.strip():
            if draft.out and draft.out[-1].strip():
                draft.out.append("")
            continue
        if (info := draft.info_line(line)) is not None:
            draft.out.append(info)
            continue
        draft.dropped += 1
    template = "\n".join(draft.out).strip("\n") + "\n"
    parsed = parse_markdown_template(
        template, doc_type, "draft", template_keys=[f.key for f in template_fields]
    )
    return MarkdownCalibration(
        template=template,
        by="code",
        kinds=parsed.data_kinds(),
        tables=tuple(draft.tables),
        dropped=draft.dropped,
    )


def _user(sample: str, baseline: str, doc_type: DocType, fields: str, errors: Sequence[str]) -> str:
    message = (
        f"<document_type>{doc_type.value}</document_type>\n\n"
        f"<item_fields>\n{fields}\n</item_fields>\n\n"
        f"<sample>\n{sample}\n</sample>\n\n"
        f"<code_draft>\n{baseline}\n</code_draft>"
    )
    if errors:
        listing = "\n".join(f"- {e}" for e in errors)
        message += (
            f"\n\nYour previous template was rejected:\n{listing}\n"
            "Return a corrected, complete template."
        )
    return message


def _fields_view(doc_type: DocType, template_fields: Iterable[TemplateField]) -> str:
    from masterba.calibration.suggest import fields_view

    extra = "\n".join(f"- template:{f.key} ({f.label})" for f in template_fields)
    return fields_view(doc_type) + (f"\n{extra}" if extra else "")


def calibrate_markdown(
    text: str,
    doc_type: DocType,
    *,
    template_fields: Sequence[TemplateField] = (),
    llm: LLM | None = None,
    accept_injection: bool = False,
) -> MarkdownCalibration:
    """The code's draft, or the model's when it passes the template parser (spec 62 s. 4)."""
    if len(text.encode("utf-8")) > MAX_TEMPLATE_BYTES:
        raise CalibrationError(f"the sample is larger than {MAX_TEMPLATE_BYTES // 1000} kB")
    try:
        draft = draft_by_code(text, doc_type, template_fields)
    except InvalidTemplateError as exc:  # a sample that code cannot read as a template
        raise CalibrationError(f"the sample could not be read as a template: {exc}") from exc
    found = find_injections(text)
    injections = tuple(f.describe() for f in found)
    if injections:
        draft = _replace(draft, injections=injections)
    if llm is None:
        return draft
    if found and not accept_injection:
        return _replace(
            draft,
            message="the model was not asked: the sample holds text that reads like "
            f"instructions to a model ({summary(found, 1)}); read it, then run again with "
            "--accept-injection",
        )
    if len(text) > MODEL_SAMPLE_CHARS:
        return _replace(
            draft, message=f"the sample is longer than {MODEL_SAMPLE_CHARS} characters; no model"
        )
    keys = [f.key for f in template_fields]
    system = load_system_prompt(PROMPT_PATH)
    guarded = GuardedLLM(llm, Masker())  # spec 30 section 2.2: the sample is masked
    fields = _fields_view(doc_type, template_fields)
    errors: list[str] = []
    spent = TokenUse()
    for _ in range(MAX_ATTEMPTS):
        try:
            result = guarded.generate(
                system=system,
                user=_user(text, draft.template, doc_type, fields, errors),
                output=MarkdownDraft,
                tool_name=TOOL_NAME,
            )
        except (LLMOutputError, ValidationError) as exc:
            errors = [scrub(str(exc))]
            continue
        except LLMError as exc:
            return _replace(draft, message=f"the model could not be used: {scrub(str(exc))}")
        spent = TokenUse(
            input=spent.input + result.input_tokens,
            output=spent.output + result.output_tokens,
            cached=spent.cached + result.cached_tokens,
        )
        answer = result.value.template.replace("\r\n", "\n")
        if not answer.endswith("\n"):
            answer += "\n"
        try:
            parsed = parse_markdown_template(answer, doc_type, "model", template_keys=keys)
        except InvalidTemplateError as exc:
            errors = str(exc).split("\n")
            continue
        return MarkdownCalibration(
            template=answer,
            by="model",
            kinds=parsed.data_kinds(),
            tables=draft.tables,
            dropped=draft.dropped,
            notes=tuple(result.value.notes),
            injections=injections,
            tokens=spent,
        )
    message = "the model's template was rejected twice: " + "; ".join(errors)
    return _replace(draft, message=message, tokens=spent)


def _replace(draft: MarkdownCalibration, **changes: object) -> MarkdownCalibration:
    from dataclasses import replace

    return replace(draft, **changes)  # type: ignore[arg-type]
