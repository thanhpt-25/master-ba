"""A stored document as Markdown through a Markdown template (spec 31, spec 32). No LLM.

The built-in templates (`md_shells`) follow the default workbook layout, so the Markdown, the
dashboard preview and the default workbook show the same sheets, columns and text.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from masterba.models import (
    Document,
    Payload,
    TestSpecContent,
    payload_diagrams,
    payload_items,
    payload_sections,
)
from masterba.models.enums import ItemStatus
from masterba.rendering.bindings import HEADER_SOURCES
from masterba.rendering.catalog import SECTION_EMPTY, VALUE_MAPS
from masterba.rendering.context import DOC_TITLES, RenderContext, TraceRow
from masterba.rendering.engine import _list_rows, _matches, field_value
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.formatting import format_value
from masterba.rendering.history import build_context
from masterba.rendering.md_shells import default_markdown_template
from masterba.rendering.md_template import (
    _FIELD,
    _VALUE,
    CASES_COUNT,
    ITEMS,
    Directive,
    MarkdownTemplate,
    Rows,
    Text,
    parse_markdown_template,
    resolve_markdown_template,
)
from masterba.rendering.preview import diagram_view
from masterba.trace_store import ProjectStore, get_config, get_document

SOURCES_LABEL = "出典"
REFS_LABEL = "対象"
DIAGRAM_TITLE = "トレース関連図"
UPSTREAM = "上流"
DOWNSTREAM = "下流"
MAX_DIAGRAM_EDGES = 200
LABEL_LIMIT = 30
NO_LINKS = "（トレースリンクがないため、関連図はありません。）"
TOO_MANY_LINKS = (
    "（リンクが {n} 件あり図が大きくなるため、関連図を省略しました。表を参照してください。）"
)


def _html_safe(text: str) -> str:
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _cell(text: str) -> str:
    safe = _html_safe(text).replace("|", "\\|").replace("\r\n", "\n")
    return safe.replace("\n", "<br>")


def _paragraphs(text: str) -> list[str]:
    """Stored prose keeps its line breaks (a hard break between two non-empty lines)."""
    lines = _html_safe(text).replace("\r\n", "\n").strip("\n").split("\n")
    last = len(lines) - 1
    return [
        f"{line}  " if i < last and line.strip() and lines[i + 1].strip() else line
        for i, line in enumerate(lines)
    ]


def _mermaid_label(code: str, name: str) -> str:
    short = name if len(name) <= LABEL_LIMIT else name[: LABEL_LIMIT - 1] + "…"
    text = f"{code}<br/>{short}" if short and short != code else code
    text = text.replace("<br/>", "\0")
    text = text.replace('"', "#quot;").replace("<", "#lt;").replace(">", "#gt;")
    return " ".join(text.replace("\0", "<br/>").split())


def trace_edges(rows: Iterable[TraceRow]) -> list[tuple[str, str]]:
    """Every link end of the table as (from, to), each once, in table order."""
    edges: dict[tuple[str, str], None] = {}
    for row in rows:
        for up in row.upstream:
            edges[(up, row.item)] = None
        for down in row.downstream:
            edges[(row.item, down)] = None
    return list(edges)


def trace_diagram(title: str, rows: Sequence[TraceRow], context: RenderContext) -> list[str]:
    """The Mermaid flowchart of spec 31 section 2, or a line saying why there is none."""
    edges = trace_edges(rows)
    if not edges:
        return [NO_LINKS]
    if len(edges) > MAX_DIAGRAM_EDGES:
        return [TOO_MANY_LINKS.format(n=len(edges))]
    own = {row.item: row for row in rows}
    upstream = {up for row in rows for up in row.upstream} - own.keys()
    ids: dict[str, str] = {}
    for a, b in edges:
        for ref in (a, b):
            ids.setdefault(ref, f"n{len(ids) + 1}")

    def node(ref: str) -> str:
        row = own.get(ref)
        code = row.code if row and row.code else context.codes.get(ref, ref)
        name = row.name if row else context.names.get(ref, "")
        return f'    {ids[ref]}["{_mermaid_label(code, name)}"]'

    groups = (
        ("up", UPSTREAM, [r for r in ids if r in upstream]),
        ("doc", title, [r for r in ids if r in own]),
        ("down", DOWNSTREAM, [r for r in ids if r not in own and r not in upstream]),
    )
    lines = ["```mermaid", "flowchart LR"]
    for key, label, refs in groups:
        if not refs:
            continue
        lines.append(f'  subgraph {key}["{_mermaid_label(label, "")}"]')
        lines += [node(ref) for ref in refs]
        lines.append("  end")
    lines += [f"  {ids[a]} --> {ids[b]}" for a, b in edges]
    lines.append("```")
    return lines


def _fence(source: str) -> str:
    """A backtick fence longer than any backtick run in `source`, at least three."""
    longest = max((len(run) for run in re.findall(r"`+", source)), default=0)
    return "`" * max(3, longest + 1)


def diagram_block(diagram: dict[str, Any]) -> list[str]:
    """One agent-drawn diagram (spec 31 section 6.4): heading, 対象 line, fenced source."""
    fence = _fence(diagram["source"])
    refs = ", ".join(diagram["refs"])
    return [
        f"### {_html_safe(diagram['kind_label'])}: {_html_safe(diagram['title'])}",
        "",
        f"{REFS_LABEL}: {_html_safe(refs)}",
        "",
        f"{fence}{diagram['language']}",
        *diagram["source"].replace("\r\n", "\n").rstrip("\n").split("\n"),
        fence,
    ]


def _value_text(value: object, field: str, value_map: str | None) -> str:
    cell = format_value(field, value, VALUE_MAPS.get(value_map or ""))
    return "" if cell is None else str(cell)


def _escape(text: str, in_table: bool) -> str:
    return _cell(text) if in_table else _html_safe(text).replace("\r\n", "\n").replace("\n", "<br>")


def _fill(line: str, pattern: re.Pattern[str], value: Callable[[str, str | None], str]) -> str:
    in_table = line.lstrip().startswith("|")
    return pattern.sub(lambda m: _escape(value(m[1], m[2]), in_table), line)


class _Renderer:
    def __init__(
        self, template: MarkdownTemplate, doc: Document, content: Payload, context: RenderContext
    ) -> None:
        self.doc, self.content, self.context = doc, content, context
        self.template = template
        self.sections = {s.key.value: s for s in payload_sections(content)}
        self.active = [i for i in payload_items(content) if i.status is ItemStatus.ACTIVE]

    def value(self, source: str, value_map: str | None) -> str:
        if source == CASES_COUNT:
            return str(len(self.active)) if isinstance(self.content, TestSpecContent) else "0"
        return _value_text(HEADER_SOURCES[source](self.doc, self.context), source, value_map)

    def _field_of(self, row: object) -> Callable[[str, str | None], str]:
        def field(name: str, value_map: str | None) -> str:
            return _value_text(field_value(row, name, self.context), name, value_map)

        return field

    def rows(self, node: Rows) -> list[str]:
        if node.source == ITEMS:
            where = dict(node.where)
            found: Sequence[object] = [i for i in self.active if _matches(i, where)]
        else:
            found = _list_rows(node.source, self.content, self.context)
        if not found:
            return [node.empty] if node.empty else []
        out = [_fill(line, _VALUE, self.value) for line in node.head]
        for row in found:
            out.append(_fill(node.row, _FIELD, self._field_of(row)))
        return out

    def directive(self, node: Directive) -> list[str]:
        if node.name == "trace_diagram":
            title = DOC_TITLES[self.doc.type]
            return [
                f"### {DIAGRAM_TITLE}",
                "",
                *trace_diagram(title, self.context.trace, self.context),
            ]
        arg = node.arg or ""
        section = self.sections.get(arg)
        if node.name == "section":
            return _paragraphs(section.body if section else SECTION_EMPTY)
        if node.name == "sources":
            if section is None or not section.sources:
                return []
            return [f"**{SOURCES_LABEL}**", "", *(f"- {_cell(s)}" for s in section.sources)]
        kinds = set(arg.split(","))
        blocks: list[str] = []
        for diagram in payload_diagrams(self.content):
            if diagram.kind.value in kinds:
                blocks += [
                    *([""] if blocks else []),
                    *diagram_block(diagram_view(diagram, self.context)),
                ]
        if not blocks:
            return [node.empty] if node.empty else []
        return blocks

    def render(self) -> str:
        out: list[str] = []
        skip_blank = False
        for node in self.template.nodes:
            if isinstance(node, Text):
                line = _fill(node.line, _VALUE, self.value)
                if skip_blank and not line.strip() and (not out or not out[-1].strip()):
                    skip_blank = False
                    continue
                out.append(line)
                skip_blank = False
                continue
            lines = self.rows(node) if isinstance(node, Rows) else self.directive(node)
            if lines:
                out += lines
                skip_blank = False
            else:
                skip_blank = True
        return "\n".join(out).rstrip("\n") + "\n"


def markdown_document(
    doc: Document,
    content: Payload,
    context: RenderContext,
    template: MarkdownTemplate | None = None,
) -> str:
    """The document as Markdown with `template` (the built-in one when None); deterministic."""
    chosen = template or parse_markdown_template(
        default_markdown_template(doc.type), doc.type, f"default {doc.type.value}.md"
    )
    if chosen.doc_type is not doc.type:
        raise InvalidTemplateError(f"template is for {chosen.doc_type}, not {doc.type}")
    return _Renderer(chosen, doc, content, context).render()


def render_markdown(
    store: ProjectStore,
    doc_id: str,
    version: int | None = None,
    templates_root: Path | None = None,
    company_id: str | None = None,
) -> str:
    """The Markdown of a stored version as it renders now, written nowhere.

    With `templates_root` the project's set (or `company_id`, a preview) picks the template;
    without it the built-in template is used.
    """
    doc, content = get_document(store, doc_id, version)
    template = None
    if templates_root is not None:
        company = company_id or get_config(store).company_id
        template = resolve_markdown_template(templates_root, company, doc.type)
    return markdown_document(doc, content, build_context(store, doc, content), template)


def markdown_filename(doc: Document) -> str:
    return f"{doc.id}.v{doc.version}.md"
