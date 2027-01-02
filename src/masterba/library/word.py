"""Word templates of a set: upload, show, remove, and tag a customer's docx (spec 60 s. 3-4).

`set_word_template` checks the file with the renderer's own parser (every tag known, the set's
template fields included) and commits `templates/companies/<set>/<TYPE>.docx`. `tag_from_report`
writes tags into the customer's own document from a spec 58 placeholder report, by code: the
person opens the tagged copy, corrects it, and uploads it.
"""

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docx.oxml.ns import qn

from masterba.calibration.placeholders.markers import has_marker
from masterba.calibration.placeholders.models import (
    PlaceholderClass,
    PlaceholderKind,
    PlaceholderReport,
)
from masterba.calibration.profile import CalibrationError
from masterba.calibration.store import valid_company
from masterba.models.enums import DocType
from masterba.rendering.docx_template import (
    DocxTemplate,
    _paragraph_text,
    _set_text,
    deterministic_zip,
    docx_template_path,
    open_docx,
    parse_docx_template,
)
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.template import DEFAULT_COMPANY, template_fields_of
from masterba.trace_store.git import commit_paths, ensure_ready

_CELL = re.compile(r"^t(\d+)\.r(\d+)\.c(\d+)$")
_PARAGRAPH = re.compile(r"^p(\d+)$")
_SDT = re.compile(r"^sdt(\d+)$")
_LABEL_END = re.compile(r"^(.*?[:：])")


def _path(root: Path, set_id: str, doc_type: DocType) -> Path:
    if set_id == DEFAULT_COMPANY:
        raise CalibrationError("the built-in set cannot be changed; clone or create a set")
    valid_company(set_id)
    return docx_template_path(root / "templates", set_id, doc_type)


def set_word_template(root: Path, set_id: str, doc_type: DocType, data: bytes) -> DocxTemplate:
    """Check and commit `<TYPE>.docx` of a company set; nothing is written when refused."""
    path = _path(root, set_id, doc_type)
    keys = [f.key for f in template_fields_of(root / "templates", set_id, doc_type)]
    template = parse_docx_template(data, doc_type, path.name, keys)
    ensure_ready(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    commit_paths(root, [path], f"template({set_id}): word {doc_type.value}")
    return template


def remove_word_template(root: Path, set_id: str, doc_type: DocType) -> bool:
    path = _path(root, set_id, doc_type)
    if not path.is_file():
        return False
    ensure_ready(root)
    path.unlink()
    commit_paths(root, [path], f"template({set_id}): remove word {doc_type.value}")
    return True


# --- tags from a placeholder report ------------------------------------------------------------


@dataclass
class Tagged:
    data: bytes
    tagged: list[dict[str, str]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)


def _tag_of(cls: PlaceholderClass) -> str | None:
    """The tag a class becomes, or None when it is not a value MasterBA prints."""
    if cls.kind is PlaceholderKind.DOCUMENT_INFO and cls.source:
        return cls.source
    if cls.kind is PlaceholderKind.EXISTING_FIELD and cls.field:
        return cls.field  # an item field, or section:<key>
    if cls.kind is PlaceholderKind.NEW_CONTENT and cls.proposed_key:
        return f"template:{cls.proposed_key}"
    return None


def _unique_cells(row: Any) -> list[Any]:
    cells: list[Any] = []
    for tc in row.iter(qn("w:tc")):
        merge = tc.find(f"{qn('w:tcPr')}/{qn('w:vMerge')}")
        if merge is not None and merge.get(qn("w:val")) in (None, "continue"):
            continue
        cells.append(tc)
    return cells


def _set_cell(tc: Any, text: str) -> None:
    paragraphs = tc.findall(qn("w:p"))
    if not paragraphs:
        paragraphs = [tc.makeelement(qn("w:p"), {})]
        tc.append(paragraphs[0])
    for extra in paragraphs[1:]:
        tc.remove(extra)
    _set_text(paragraphs[0], text)


class _Document:
    def __init__(self, document: Any) -> None:
        body = document.element.body
        self.paragraphs = [c for c in body.iterchildren() if c.tag == qn("w:p")]
        self.tables = [c for c in body.iterchildren() if c.tag == qn("w:tbl")]
        self.sdts = list(body.iter(qn("w:sdt")))


def _value_place(doc: _Document, location: str, tag: str) -> str | None:
    """Write a value or section tag at `location`; the reason when it cannot."""
    section = tag.startswith("section:")
    if (m := _PARAGRAPH.match(location)) is not None:
        index = int(m[1]) - 1
        if index >= len(doc.paragraphs):
            return "the paragraph is not in the document"
        p = doc.paragraphs[index]
        if section:
            _set_text(p, f"{{{{section {tag.removeprefix('section:')}}}}}")
            return None
        if not tag.startswith("$"):
            return "an item value needs a repeated row or block; tag it by hand"
        text = _paragraph_text(p)
        label = _LABEL_END.match(text)
        _set_text(p, f"{label[1] if label else text.rstrip() + ' '}{{{{{tag}}}}}")
        return None
    if (m := _CELL.match(location)) is not None:
        if section or not tag.startswith("$"):
            return "an item value in a key/value cell needs a repeated row; tag it by hand"
        table, row, col = (int(m[1]) - 1, int(m[2]) - 1, int(m[3]) - 1)
        rows = list(doc.tables[table].iter(qn("w:tr"))) if table < len(doc.tables) else []
        cells = _unique_cells(rows[row]) if row < len(rows) else []
        if col >= len(cells):
            return "the cell is not in the document"
        _set_cell(cells[col], f"{{{{{tag}}}}}")
        return None
    if (m := _SDT.match(location)) is not None:
        index = int(m[1]) - 1
        if index >= len(doc.sdts) or section or not tag.startswith("$"):
            return "only a document value goes into a content control"
        texts = list(doc.sdts[index].iter(qn("w:t")))
        if not texts:
            return "the content control holds no text to replace"
        texts[0].text = f"{{{{{tag}}}}}"
        for node in texts[1:]:
            node.text = ""
        return None
    return "the location cannot be tagged by code"


def _repeat_row(doc: _Document, table_no: int, columns: dict[int, str]) -> str | None:
    """Turn the first empty row under an empty table's header into a repeated row."""
    if table_no >= len(doc.tables):
        return "the table is not in the document"
    tbl = doc.tables[table_no]
    rows = list(tbl.iter(qn("w:tr")))
    if len(rows) < 2:
        return "the table has no row under its header"
    template = rows[1]
    for extra in rows[2:]:
        if not _paragraph_text(extra).strip():
            extra.getparent().remove(extra)
    cells = _unique_cells(template)
    for col, tc in enumerate(cells):
        tag = columns.get(col)
        text = f"{{{{{tag}}}}}" if tag else ""
        if col == 0:
            text = "{{#items}}" + text
        _set_cell(tc, text)
    return None


def tag_from_report(sample: Path, report: PlaceholderReport) -> Tagged:
    """A copy of the customer's docx with the report's classes written as tags."""
    if report.format != "docx":
        raise CalibrationError("the placeholder report is not of a Word template")
    document = open_docx(sample.read_bytes(), sample.name)
    doc = _Document(document)
    by_id = {c.id: c for c in report.candidates}
    result = Tagged(b"")
    tables: dict[int, dict[int, str]] = {}
    for cls in report.classes:
        candidate = by_id[cls.candidate]
        entry = {"candidate": cls.candidate, "location": candidate.location}
        tag = _tag_of(cls)
        if tag is None:
            result.skipped.append({**entry, "reason": f"{cls.kind.value}: left as it is"})
            continue
        cell = _CELL.match(candidate.location)
        empty_table = any(s.value == "empty_table" for s in candidate.signals)
        if cell is not None and empty_table and not tag.startswith(("$", "section:")):
            tables.setdefault(int(cell[1]) - 1, {})[int(cell[3]) - 1] = tag
            result.tagged.append({**entry, "tag": f"{{{{{tag}}}}} (repeated row)"})
            continue
        reason = _value_place(doc, candidate.location, tag)
        if reason:
            result.skipped.append({**entry, "reason": reason})
        else:
            result.tagged.append({**entry, "tag": f"{{{{{tag}}}}}"})
    for table_no, columns in sorted(tables.items()):
        reason = _repeat_row(doc, table_no, columns)
        if reason:
            result.skipped.append(
                {"candidate": "", "location": f"t{table_no + 1}", "reason": reason}
            )
    buffer = io.BytesIO()
    document.save(buffer)
    result.data = deterministic_zip(buffer.getvalue())
    return result


def check_tagged(data: bytes, doc_type: DocType, keys: Iterable[str]) -> list[str]:
    """What the parser would refuse in a tagged copy (empty = it would load)."""
    try:
        parse_docx_template(data, doc_type, "tagged.docx", keys)
    except InvalidTemplateError as exc:
        return str(exc).split("\n")
    return []


def marker_left(data: bytes) -> bool:
    """Whether marker text (〇〇, ＜記入＞ ...) is still in the body."""
    document = open_docx(data, "tagged.docx")
    return any(has_marker(_paragraph_text(p)) for p in document.element.body.iter(qn("w:p")))


__all__ = [
    "Tagged",
    "check_tagged",
    "marker_left",
    "remove_word_template",
    "set_word_template",
    "tag_from_report",
]
