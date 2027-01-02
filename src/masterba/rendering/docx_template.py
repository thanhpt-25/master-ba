"""Word templates: read, check and fill a set's `<TYPE>.docx` (spec 60). No model, no macro.

A Word template is the customer's own `.docx` with tags in its text:

- a value `{{$document.id}}` (the header sources of spec 02) anywhere in a paragraph or a cell,
  also in the page headers and footers;
- a section `{{section <key>}}` alone in a paragraph: the paragraph becomes the section's body,
  one paragraph per line, in the tag paragraph's style;
- a repeated table row: a row with `{{#items}}` (or `{{#items where="kind=screen"}}`, or a list
  source such as `{{#revisions}}`) in one of its cells is printed once per item or list row, its
  `{{field}}` tags filled (`template:<key>` included, spec 59); the marker is removed;
- a repeated block of paragraphs between a paragraph `{{#items ...}}` and a paragraph
  `{{/items}}`.

A paragraph whose tags are filled is written as one run in the format of its first run: python-docx
cannot keep a format change inside a tag that Word split over several runs.
"""

import datetime as dt
import io
import re
import zipfile
from collections.abc import Callable, Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docx
from docx.oxml.ns import qn

from masterba.models import Document, Payload
from masterba.models.enums import DocType, ItemStatus
from masterba.models.payloads import SECTIONS_BY_TYPE, payload_items, payload_sections
from masterba.rendering.bindings import HEADER_SOURCES, list_sources, template_names
from masterba.rendering.catalog import SECTION_EMPTY, VALUE_MAPS
from masterba.rendering.context import RenderContext
from masterba.rendering.engine import _list_rows, _matches, field_value
from masterba.rendering.errors import InvalidTemplateError, RenderValidationError
from masterba.rendering.formatting import format_value
from masterba.rendering.md_template import ITEMS, item_fields
from masterba.rendering.template import DEFAULT_COMPANY, template_fields_of

MAX_DOCX_BYTES = 5_000_000
ZIP_TIME = (1980, 1, 1, 0, 0, 0)

_TAG = re.compile(r"\{\{(.*?)\}\}")
_VALUE = re.compile(r"^\s*(\$[\w.]+)(?:\|(\w+))?\s*$")
_FIELD = re.compile(r"^\s*(template:[a-z][a-z0-9_]*|\$?[\w.]+)(?:\|(\w+))?\s*$")
_SECTION = re.compile(r"^\s*section\s+(\w+)\s*$")
_OPEN = re.compile(r'^\s*#(\w+)((?:\s+\w+="[^"]*")*)\s*$')
_CLOSE = re.compile(r"^\s*/(\w+)\s*$")
_ATTR = re.compile(r'(\w+)="([^"]*)"')


def check_docx_file(data: bytes, name: str) -> None:
    """Refuse anything that is not a plain, small `.docx` before parsing it."""
    if not name.lower().endswith(".docx"):
        raise InvalidTemplateError(f"{name}: a Word template must be a .docx file (not .docm)")
    if len(data) > MAX_DOCX_BYTES:
        raise InvalidTemplateError(f"{name}: larger than {MAX_DOCX_BYTES // 1_000_000} MB")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise InvalidTemplateError(f"{name}: not a Word document")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if any(n.lower().endswith("vbaproject.bin") for n in archive.namelist()):
            raise InvalidTemplateError(f"{name}: the document carries macros")


def open_docx(data: bytes, name: str) -> Any:
    check_docx_file(data, name)
    try:
        return docx.Document(io.BytesIO(data))
    except Exception as exc:  # python-docx raises many types on corrupt files
        raise InvalidTemplateError(f"{name}: the document cannot be read: {exc}") from exc


def _paragraph_text(p: Any) -> str:
    return "".join(t.text or "" for t in p.iter(qn("w:t")))


def _children(body: Any) -> list[Any]:
    return [c for c in body.iterchildren() if c.tag in (qn("w:p"), qn("w:tbl"))]


def _parts(document: Any) -> list[Any]:
    """The body and every page header and footer, once each."""
    parts = [document.element.body]
    seen: set[int] = set()
    for section in document.sections:
        for part in (
            section.header,
            section.footer,
            section.first_page_header,
            section.first_page_footer,
            section.even_page_header,
            section.even_page_footer,
        ):
            if part.is_linked_to_previous:
                continue
            element = part._element
            if id(element) not in seen:
                seen.add(id(element))
                parts.append(element)
    return parts


@dataclass(frozen=True)
class Block:
    source: str  # `items` or a list source without `$`
    where: tuple[tuple[str, str], ...]


class _Checker:
    def __init__(self, doc_type: DocType, where: str, template_keys: Iterable[str]) -> None:
        self.doc_type = doc_type
        self.where = where
        self.template = template_names(template_keys)
        self.errors: list[str] = []
        self.kinds: list[str] = []

    def fail(self, at: str, text: str) -> None:
        self.errors.append(f"{self.where} {at}: {text}")

    def map_name(self, at: str, name: str | None) -> None:
        if name is not None and name not in VALUE_MAPS:
            self.fail(at, f"unknown value map {name!r}")

    def block(self, at: str, match: re.Match[str]) -> Block | None:
        source = match[1]
        attrs = dict(_ATTR.findall(match[2] or ""))
        unknown = sorted(set(attrs) - {"where"})
        if unknown:
            self.fail(at, f"unknown attribute {', '.join(unknown)}")
        lists = {k.removeprefix("$") for k in list_sources(self.doc_type)}
        if source != ITEMS and source not in lists:
            known = ", ".join(["items", *sorted(lists)])
            self.fail(at, f"unknown repeat source {source} (known: {known})")
            return None
        where: list[tuple[str, str]] = []
        for part in filter(None, (p.strip() for p in attrs.get("where", "").split(","))):
            key, sep, value = part.partition("=")
            if source != ITEMS or not sep or key.strip() not in item_fields(self.doc_type):
                self.fail(at, f"where {part!r} is not field=value of an item")
            where.append((key.strip(), value.strip()))
        return Block(source, tuple(where))

    def fields_of(self, block: Block | None) -> frozenset[str]:
        if block is None:
            return frozenset()
        if block.source == ITEMS:
            return item_fields(self.doc_type) | self.template
        return list_sources(self.doc_type)[f"${block.source}"]

    def text(self, at: str, text: str, block: Block | None) -> None:
        """Every tag of a text outside block markers."""
        for match in _TAG.finditer(text):
            inner = match[1]
            if (value := _VALUE.match(inner)) and value[1] in HEADER_SOURCES:
                self.map_name(at, value[2])
                self.kinds.append(f"header:{value[1]}")
                continue
            if _OPEN.match(inner) or _CLOSE.match(inner):
                continue  # markers are read by the walk
            if (section := _SECTION.match(inner)) is not None:
                self.fail(at, f"{{{{section {section[1]}}}}} must stand alone in a paragraph")
                continue
            field = _FIELD.match(inner)
            allowed = self.fields_of(block)
            if field is None or field[1] not in allowed:
                where = "outside a repeated row or block" if block is None else "here"
                self.fail(at, f"unknown tag {match[0]} {where}")
                continue
            self.map_name(at, field[2])
            if block is not None and block.source == ITEMS:
                self.kinds.append(f"field:{field[1]}")
            elif block is not None:
                self.kinds.append(f"list:${block.source}")

    def section(self, at: str, key: str) -> None:
        keys = [k.value for k in SECTIONS_BY_TYPE.get(self.doc_type, ())]
        if key not in keys:
            self.fail(at, f"unknown section {key} (known: {', '.join(keys) or 'none'})")
        else:
            self.kinds.append(f"section:{key}")


def _row_marker(row: Any) -> re.Match[str] | None:
    for match in _TAG.finditer(_paragraph_text(row)):
        if (opened := _OPEN.match(match[1])) is not None:
            return opened
    return None


def _walk(body: Any, check: _Checker, label: str) -> None:
    block: Block | None = None
    opened_at = ""
    for number, child in enumerate(_children(body), start=1):
        at = f"{label}{number}"
        if child.tag == qn("w:tbl"):
            for r, row in enumerate(child.iter(qn("w:tr")), start=1):
                marker = _row_marker(row)
                row_block = check.block(f"{at}.r{r}", marker) if marker else None
                check.text(f"{at}.r{r}", _paragraph_text(row), row_block or block)
            continue
        text = _paragraph_text(child).strip()
        whole = _TAG.fullmatch(text)
        if whole and (opened := _OPEN.match(whole[1])) is not None:
            if block is not None:
                check.fail(at, "a repeated block cannot start inside another")
            block, opened_at = check.block(at, opened), at
            continue
        if whole and (closed := _CLOSE.match(whole[1])) is not None:
            if block is None and not opened_at:
                check.fail(at, f"{{{{/{closed[1]}}}}} without an open block")
            block, opened_at = None, ""
            continue
        if whole and (section := _SECTION.match(whole[1])) is not None:
            check.section(at, section[1])
            continue
        check.text(at, text, block)
    if opened_at:
        check.fail(opened_at, "the repeated block is not closed")


@dataclass(frozen=True)
class DocxTemplate:
    doc_type: DocType
    data: bytes
    kinds: tuple[str, ...]
    name: str = "template.docx"


def parse_docx_template(
    data: bytes, doc_type: DocType, name: str = "template.docx", template_keys: Iterable[str] = ()
) -> DocxTemplate:
    """Check a Word template; raises `InvalidTemplateError` listing every problem."""
    document = open_docx(data, name)
    check = _Checker(doc_type, name, template_keys)
    for index, part in enumerate(_parts(document)):
        _walk(part, check, "p" if index == 0 else f"h{index}.p")
    if check.errors:
        raise InvalidTemplateError("\n".join(check.errors))
    return DocxTemplate(doc_type, data, tuple(dict.fromkeys(check.kinds)), name)


def docx_template_path(templates_root: Path, company_id: str, doc_type: DocType) -> Path:
    return templates_root / "companies" / company_id / f"{doc_type.value}.docx"


def resolve_docx(templates_root: Path, company_id: str, doc_type: DocType) -> DocxTemplate | None:
    """The set's Word template of this type, or None; the built-in set has none (spec 60)."""
    if company_id == DEFAULT_COMPANY or Path(company_id).name != company_id:
        return None
    path = docx_template_path(templates_root, company_id, doc_type)
    if not path.is_file():
        return None
    keys = [f.key for f in template_fields_of(templates_root, company_id, doc_type)]
    return parse_docx_template(path.read_bytes(), doc_type, path.name, keys)


# --- filling ---------------------------------------------------------------------------------


def _set_text(p: Any, text: str) -> None:
    """Write `text` into the paragraph as its first run, in that run's format."""
    runs = p.findall(qn("w:r"))
    for extra in runs[1:]:
        p.remove(extra)
    if runs:
        run = runs[0]
        for child in list(run):
            if child.tag != qn("w:rPr"):
                run.remove(child)
    else:
        run = p.makeelement(qn("w:r"), {})
        p.append(run)
    for n, line in enumerate(text.split("\n")):
        if n:
            run.append(run.makeelement(qn("w:br"), {}))
        node = run.makeelement(qn("w:t"), {})
        node.text = line
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        run.append(node)


def _value_text(value: object, field: str, value_map: str | None) -> str:
    cell = format_value(field, value, VALUE_MAPS.get(value_map or ""))
    return "" if cell is None else str(cell)


Lookup = Callable[[str], str | None]


class _Filler:
    def __init__(self, doc: Document, content: Payload, context: RenderContext) -> None:
        self.doc, self.content, self.context = doc, content, context
        self.sections = {s.key.value: s for s in payload_sections(content)}
        self.active = [i for i in payload_items(content) if i.status is ItemStatus.ACTIVE]

    def header(self, inner: str) -> str | None:
        value = _VALUE.match(inner)
        if value is None or value[1] not in HEADER_SOURCES:
            return None
        raw = HEADER_SOURCES[value[1]](self.doc, self.context)
        return _value_text(raw, value[1], value[2])

    def row_lookup(self, row: object) -> Lookup:
        def lookup(inner: str) -> str | None:
            if (head := self.header(inner)) is not None:
                return head
            field = _FIELD.match(inner)
            if field is None:
                return None
            return _value_text(field_value(row, field[1], self.context), field[1], field[2])

        return lookup

    def fill(self, p: Any, lookup: Lookup) -> None:
        text = _paragraph_text(p)
        if "{{" not in text:
            return

        def replace(match: re.Match[str]) -> str:
            inner = match[1]
            if _OPEN.match(inner) or _CLOSE.match(inner):
                return ""
            found = lookup(inner)
            return match[0] if found is None else found

        _set_text(p, _TAG.sub(replace, text))

    def rows_of(self, block: Block) -> Sequence[object]:
        if block.source == ITEMS:
            where = dict(block.where)
            return [i for i in self.active if _matches(i, where)]
        return _list_rows(f"${block.source}", self.content, self.context)

    def block_of(self, match: re.Match[str]) -> Block:
        where = []
        attrs = dict(_ATTR.findall(match[2] or ""))
        for part in filter(None, (p.strip() for p in attrs.get("where", "").split(","))):
            key, _, value = part.partition("=")
            where.append((key.strip(), value.strip()))
        return Block(match[1], tuple(where))

    def table(self, tbl: Any) -> None:
        for row in list(tbl.iter(qn("w:tr"))):
            marker = _row_marker(row)
            if marker is None:
                for p in row.iter(qn("w:p")):
                    self.fill(p, self.header)
                continue
            parent = row.getparent()
            anchor = row
            for found in self.rows_of(self.block_of(marker)):
                copy = deepcopy(row)
                for p in copy.iter(qn("w:p")):
                    self.fill(p, self.row_lookup(found))
                anchor.addnext(copy)
                anchor = copy
            parent.remove(row)

    def section(self, p: Any, key: str) -> None:
        section = self.sections.get(key)
        body = section.body if section else SECTION_EMPTY
        lines = [line for line in body.replace("\r\n", "\n").split("\n")] or [""]
        anchor = p
        for line in lines:
            copy = deepcopy(p)
            _set_text(copy, line)
            anchor.addnext(copy)
            anchor = copy
        p.getparent().remove(p)

    def body(self, body: Any) -> None:
        children = _children(body)
        index = 0
        while index < len(children):
            child = children[index]
            index += 1
            if child.tag == qn("w:tbl"):
                self.table(child)
                continue
            text = _paragraph_text(child).strip()
            whole = _TAG.fullmatch(text)
            if whole and (section := _SECTION.match(whole[1])) is not None:
                self.section(child, section[1])
                continue
            if whole and (opened := _OPEN.match(whole[1])) is not None:
                end = index
                while end < len(children) and not (
                    (m := _TAG.fullmatch(_paragraph_text(children[end]).strip()))
                    and _CLOSE.match(m[1])
                ):
                    end += 1
                inner = children[index:end]
                closing = children[end] if end < len(children) else None
                anchor = closing if closing is not None else inner[-1] if inner else child
                for found in self.rows_of(self.block_of(opened)):
                    for node in inner:
                        copy = deepcopy(node)
                        paragraphs = [copy] if copy.tag == qn("w:p") else copy.iter(qn("w:p"))
                        for p in paragraphs:
                            self.fill(p, self.row_lookup(found))
                        anchor.addprevious(copy)
                for node in [child, *inner, *([closing] if closing is not None else [])]:
                    node.getparent().remove(node)
                index = end + 1
                continue
            self.fill(child, self.header)


def _fixed_properties(document: Any, doc: Document, context: RenderContext) -> None:
    """Core properties that do not change between two renders of the same version."""
    props = document.core_properties
    try:
        day = dt.date.fromisoformat(context.created_on or "")
    except ValueError:
        day = dt.date(2000, 1, 1)
    moment = dt.datetime.combine(day, dt.time())
    props.created = moment
    props.modified = moment
    props.last_modified_by = context.author or ""
    props.revision = doc.version
    props.title = f"{doc.id} v{doc.version}"


def deterministic_zip(data: bytes) -> bytes:
    """The same archive with fixed times and order-preserving entries (byte-deterministic)."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for info in source.infolist():
            entry = zipfile.ZipInfo(info.filename, ZIP_TIME)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o600 << 16
            target.writestr(entry, source.read(info.filename))
    return out.getvalue()


def docx_document(
    doc: Document, content: Payload, context: RenderContext, template: DocxTemplate
) -> bytes:
    """The document filled into a Word template; byte-deterministic for the same input."""
    if template.doc_type is not doc.type:
        raise InvalidTemplateError(f"template is for {template.doc_type}, not {doc.type}")
    document = open_docx(template.data, template.name)
    filler = _Filler(doc, content, context)
    for part in _parts(document):
        filler.body(part)
    _fixed_properties(document, doc, context)
    buffer = io.BytesIO()
    try:
        document.save(buffer)
    except ValueError as exc:  # a character XML cannot hold
        raise RenderValidationError(f"content has a character Word cannot store: {exc}") from exc
    return deterministic_zip(buffer.getvalue())


__all__ = [
    "DocxTemplate",
    "check_docx_file",
    "docx_document",
    "docx_template_path",
    "parse_docx_template",
    "resolve_docx",
]
