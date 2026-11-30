"""A stored document as Markdown with a Mermaid trace diagram (spec 31). No LLM.

Built from `preview_sheets`, so the Markdown, the dashboard preview and the default workbook
show the same sheets, columns and text.
"""

import re
from collections.abc import Iterable, Sequence
from typing import Any

from masterba.models import Document, Payload
from masterba.rendering.context import DOC_TITLES, RenderContext, TraceRow
from masterba.rendering.history import build_context
from masterba.rendering.preview import preview_sheets
from masterba.trace_store import ProjectStore, get_document

NO_ROWS = "（該当する項目はありません。）"
SOURCES_LABEL = "出典"
REFS_LABEL = "対象"
COVER_HEADERS = ("項目", "内容")
TRACE_KEY = "trace"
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


def _table(columns: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    if not rows:
        return [NO_ROWS]
    lines = [
        "| " + " | ".join(_cell(c) for c in columns) + " |",
        "|" + "|".join(" --- " for _ in columns) + "|",
    ]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return lines


def _quote(text: str) -> list[str]:
    return [f"> {_html_safe(line)}" if line else ">" for line in text.split("\n")]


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


def _front_matter(doc: Document) -> list[str]:
    return [
        "---",
        f"document: {doc.id}",
        f"type: {doc.type.value}",
        f"version: {doc.version}",
        f"status: {doc.status.value}",
        f"title: {DOC_TITLES[doc.type]}",
        "---",
    ]


def _sheet(sheet: dict[str, Any], title: str, context: RenderContext) -> list[str]:
    lines = [f"## {_html_safe(sheet['name'])}", ""]
    kind = sheet["kind"]
    if kind == "section":
        body = sheet["body"] or sheet["empty_text"]
        lines += _paragraphs(body)
        if sheet["sources"]:
            lines += ["", f"**{SOURCES_LABEL}**", ""]
            lines += [f"- {_cell(source)}" for source in sheet["sources"]]
    elif kind == "note":
        if not sheet.get("diagrams"):
            lines += _quote(sheet["note"] or "")
    else:
        if sheet.get("note"):
            lines += [*_quote(sheet["note"]), ""]
        lines += _table(sheet["columns"], sheet["rows"])
        if sheet["key"] == TRACE_KEY:
            lines += ["", f"### {DIAGRAM_TITLE}", "", *trace_diagram(title, context.trace, context)]
    for index, diagram in enumerate(sheet.get("diagrams", [])):
        if index or kind != "note":
            lines.append("")
        lines += diagram_block(diagram)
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


def markdown_document(doc: Document, content: Payload, context: RenderContext) -> str:
    """The document as Markdown (spec 31 section 1); deterministic for the same inputs."""
    sheets = preview_sheets(doc, content, context)
    title = DOC_TITLES[doc.type]
    lines = [*_front_matter(doc), "", f"# {title}", ""]
    for sheet in sheets:
        if sheet["kind"] == "cover":
            lines += [*_table(COVER_HEADERS, sheet["rows"]), ""]
            continue
        lines += [*_sheet(sheet, title, context), ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def render_markdown(store: ProjectStore, doc_id: str, version: int | None = None) -> str:
    """The Markdown of a stored version as it renders now, written nowhere."""
    doc, content = get_document(store, doc_id, version)
    return markdown_document(doc, content, build_context(store, doc, content))


def markdown_filename(doc: Document) -> str:
    return f"{doc.id}.v{doc.version}.md"
