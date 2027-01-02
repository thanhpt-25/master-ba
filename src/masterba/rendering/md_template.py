"""Markdown templates: parse, validate and resolve (spec 32 section 1). No LLM, nothing runs.

A template is Markdown with four kinds of placeholders: values (`{{$document.id}}`), row blocks
(`<!-- rows items where="kind=screen" -->` ... `<!-- /rows -->`), block directives on their own
line (`{{section background}}`, `{{sources background}}`, `{{diagrams screen_flow}}`,
`{{trace_diagram}}`) and, inside a row line, item or list fields (`{{requirement_id}}`).
"""

import re
import typing
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from masterba.models import PAYLOAD_BY_TYPE
from masterba.models.enums import DocType
from masterba.models.payloads import DIAGRAMS_BY_TYPE, SECTIONS_BY_TYPE
from masterba.rendering.bindings import (
    HEADER_SOURCES,
    VERIFIES_NAME_FIELD,
    derived_fields,
    list_sources,
    template_names,
)
from masterba.rendering.catalog import VALUE_MAPS
from masterba.rendering.errors import InvalidTemplateError, TemplateNotFoundError
from masterba.rendering.template import DEFAULT_COMPANY, template_fields_of

MAX_TEMPLATE_BYTES = 200_000
CASES_COUNT = "$cases.count"
VALUE_SOURCES = frozenset({*HEADER_SOURCES, CASES_COUNT})
ITEMS = "items"
DIRECTIVES = ("section", "sources", "diagrams", "trace_diagram")

_VALUE = re.compile(r"\{\{\s*(\$[\w.]+)(?:\|(\w+))?\s*\}\}")
_FIELD = re.compile(r"\{\{\s*(template:[a-z][a-z0-9_]*|\$?[\w.]+)(?:\|(\w+))?\s*\}\}")
_ANY = re.compile(r"\{\{.*?\}\}")
_DIRECTIVE = re.compile(r'^\{\{\s*(\w+)(?:\s+([\w,]+))?(?:\s+empty="([^"]*)")?\s*\}\}$')
_ROWS = re.compile(r"^<!--\s*rows\s+(\$?\w+)((?:\s+\w+=\"[^\"]*\")*)\s*-->$")
_ROWS_END = re.compile(r"^<!--\s*/rows\s*-->$")
_ATTR = re.compile(r'(\w+)="([^"]*)"')


@dataclass(frozen=True)
class Text:
    line: str


@dataclass(frozen=True)
class Rows:
    source: str  # `items` or a list source
    where: tuple[tuple[str, str], ...]
    empty: str | None
    head: tuple[str, ...]  # printed once before the first row
    row: str  # printed per row


@dataclass(frozen=True)
class Directive:
    name: str
    arg: str | None
    empty: str | None


Node = Text | Rows | Directive


@dataclass(frozen=True)
class MarkdownTemplate:
    doc_type: DocType
    nodes: tuple[Node, ...]
    path: Path | None = None

    def data_kinds(self) -> tuple[str, ...]:
        """What the template prints, as the coverage kinds of spec 32 section 4, in order."""
        kinds: list[str] = []
        for node in self.nodes:
            lines: list[str] = []
            if isinstance(node, Text):
                lines = [node.line]
            elif isinstance(node, Rows):
                lines = list(node.head)
                if node.source == ITEMS:
                    kinds += [f"field:{m[1]}" for m in _FIELD.finditer(node.row)]
                else:
                    kinds.append(f"list:{node.source}")
            elif node.name == "trace_diagram":
                kinds.append("trace_diagram")
            elif node.name == "section" and node.arg:
                kinds.append(f"section:{node.arg}")
            elif node.name == "diagrams" and node.arg:
                kinds += [f"diagram:{k}" for k in node.arg.split(",")]
            for line in lines:
                kinds += [f"header:{m[1]}" for m in _VALUE.finditer(line)]
        return tuple(dict.fromkeys(kinds))


def item_fields(doc_type: DocType) -> frozenset[str]:
    """Fields a row line over `items` may print for this document type."""
    items = PAYLOAD_BY_TYPE[doc_type].model_fields["items"].annotation
    (item_model,) = typing.get_args(items)
    own = set(item_model.model_fields) - {"template_fields"}  # printed as template:<key>
    return frozenset({*own, *derived_fields(doc_type), VERIFIES_NAME_FIELD})


class _Checker:
    def __init__(self, doc_type: DocType, where: str, template_keys: Iterable[str] = ()) -> None:
        self.doc_type = doc_type
        self.where = where
        self.errors: list[str] = []
        self.template = template_names(template_keys)

    def fail(self, number: int, text: str) -> None:
        self.errors.append(f"{self.where} line {number}: {text}")

    def map_name(self, number: int, name: str | None) -> None:
        if name is not None and name not in VALUE_MAPS:
            self.fail(number, f"unknown value map {name!r} (known: {', '.join(VALUE_MAPS)})")

    def values(self, number: int, line: str) -> None:
        for match in _VALUE.finditer(line):
            if match[1] not in VALUE_SOURCES:
                self.fail(number, f"unknown value {match[1]}")
            self.map_name(number, match[2])
        rest = _VALUE.sub("", line)
        for match in _ANY.finditer(rest):
            self.fail(number, f"unknown placeholder {match[0]}")

    def fields(self, number: int, line: str, allowed: frozenset[str]) -> None:
        found = False
        for match in _FIELD.finditer(line):
            name = match[1]
            if name.startswith("$") and name in VALUE_SOURCES:
                self.fail(number, f"{name} is a document value; use it outside the row block")
            elif name not in allowed:
                self.fail(number, f"unknown field {name} (known: {', '.join(sorted(allowed))})")
            self.map_name(number, match[2])
            found = True
        if not found:
            self.fail(number, "the row line has no {{field}}")
        for match in _ANY.finditer(_FIELD.sub("", line)):
            self.fail(number, f"unknown placeholder {match[0]}")

    def directive(self, number: int, name: str, arg: str | None) -> None:
        if name not in DIRECTIVES:
            self.fail(number, f"unknown directive {name} (known: {', '.join(DIRECTIVES)})")
            return
        if name == "trace_diagram":
            if arg:
                self.fail(number, "trace_diagram takes no argument")
            return
        if not arg:
            self.fail(number, f"{name} needs an argument")
            return
        if name in {"section", "sources"}:
            keys = [k.value for k in SECTIONS_BY_TYPE.get(self.doc_type, ())]
            if arg not in keys:
                self.fail(number, f"unknown section {arg} (known: {', '.join(keys) or 'none'})")
            return
        kinds = [k.value for k in DIAGRAMS_BY_TYPE.get(self.doc_type, ())]
        for kind in arg.split(","):
            if kind not in kinds:
                self.fail(
                    number, f"unknown diagram kind {kind} (known: {', '.join(kinds) or 'none'})"
                )


def _rows_open(
    check: _Checker, number: int, match: re.Match[str]
) -> tuple[str, tuple[tuple[str, str], ...], str | None, frozenset[str]]:
    source = match[1]
    attrs = dict(_ATTR.findall(match[2] or ""))
    unknown = sorted(set(attrs) - {"where", "empty"})
    if unknown:
        check.fail(number, f"unknown rows attribute {', '.join(unknown)}")
    where: list[tuple[str, str]] = []
    if source == ITEMS:
        allowed = item_fields(check.doc_type) | check.template
        for part in filter(None, (p.strip() for p in attrs.get("where", "").split(","))):
            key, sep, value = part.partition("=")
            if not sep or key.strip() not in allowed:
                check.fail(number, f"where {part!r} is not field=value of an item")
            where.append((key.strip(), value.strip()))
    else:
        lists = list_sources(check.doc_type)
        if source not in lists:
            known = ", ".join([ITEMS, *lists])
            check.fail(number, f"unknown rows source {source} (known: {known})")
        if "where" in attrs:
            check.fail(number, "where applies only to items")
        allowed = lists.get(source, frozenset())
    return source, tuple(where), attrs.get("empty"), allowed


def parse_markdown_template(
    text: str,
    doc_type: DocType,
    where: str = "template",
    path: Path | None = None,
    template_keys: Iterable[str] = (),
) -> MarkdownTemplate:
    """Parse and validate; raises `InvalidTemplateError` listing every problem with its line.

    `template_keys` are the set's template fields: a row over items may print `template:<key>`.
    """
    if len(text.encode("utf-8")) > MAX_TEMPLATE_BYTES:
        raise InvalidTemplateError(f"{where}: larger than {MAX_TEMPLATE_BYTES // 1000} kB")
    check = _Checker(doc_type, where, template_keys)
    nodes: list[Node] = []
    block: tuple[int, str, tuple[tuple[str, str], ...], str | None, frozenset[str]] | None = None
    body: list[tuple[int, str]] = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        stripped = line.strip()
        if (opened := _ROWS.match(stripped)) is not None:
            if block is not None:
                check.fail(number, "a rows block cannot start inside another")
                continue
            block = (number, *_rows_open(check, number, opened))
            body = []
            continue
        if _ROWS_END.match(stripped):
            if block is None:
                check.fail(number, "<!-- /rows --> without an open rows block")
                continue
            start, source, conditions, empty, allowed = block
            filled = [(n, b) for n, b in body if b.strip()]
            if not filled:
                check.fail(start, "the rows block has no row line")
            else:
                row_number, row = filled[-1]
                check.fields(row_number, row, allowed)
                head = [b for n, b in body if n < row_number]
                for n, b in body:
                    if n < row_number:
                        check.values(n, b)
                nodes.append(Rows(source, conditions, empty, tuple(head), row))
            block = None
            continue
        if block is not None:
            body.append((number, line))
            continue
        if (directive := _DIRECTIVE.match(stripped)) is not None and not stripped.startswith("{{$"):
            check.directive(number, directive[1], directive[2])
            nodes.append(Directive(directive[1], directive[2], directive[3]))
            continue
        check.values(number, line)
        nodes.append(Text(line))
    if block is not None:
        check.fail(block[0], "the rows block is not closed with <!-- /rows -->")
    if check.errors:
        raise InvalidTemplateError("\n".join(check.errors))
    return MarkdownTemplate(doc_type, tuple(nodes), path)


def markdown_template_path(templates_root: Path, company_id: str, doc_type: DocType) -> Path:
    if Path(company_id).name != company_id or company_id in {"", ".", ".."}:
        raise InvalidTemplateError(f"invalid company id {company_id!r}")
    folder = (
        templates_root / DEFAULT_COMPANY
        if company_id == DEFAULT_COMPANY
        else templates_root / "companies" / company_id
    )
    return folder / f"{doc_type.value}.md"


def load_markdown_template(
    path: Path, doc_type: DocType, template_keys: Iterable[str] = ()
) -> MarkdownTemplate:
    try:
        text = path.read_text("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidTemplateError(f"{path}: {exc}") from exc
    return parse_markdown_template(text, doc_type, path.name, path, template_keys)


def resolve_markdown_template(
    templates_root: Path, company_id: str, doc_type: DocType
) -> MarkdownTemplate:
    """The set's `<TYPE>.md` when it has one, otherwise the built-in template."""
    own = markdown_template_path(templates_root, company_id, doc_type)
    if company_id != DEFAULT_COMPANY and own.is_file():
        keys = [f.key for f in template_fields_of(templates_root, company_id, doc_type)]
        return load_markdown_template(own, doc_type, keys)
    default = markdown_template_path(templates_root, DEFAULT_COMPANY, doc_type)
    if not default.is_file():
        raise TemplateNotFoundError(f"no Markdown template for {doc_type.value} ({default})")
    return load_markdown_template(default, doc_type)
