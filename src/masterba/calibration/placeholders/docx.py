"""Placeholder candidates of a Word template (spec 58 section 5); no model, no macro."""

import re
import zipfile
from pathlib import Path
from typing import Any

import docx
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from masterba.calibration.placeholders.collect import Collector
from masterba.calibration.placeholders.markers import TAG, has_marker, is_instruction, tags
from masterba.calibration.placeholders.models import PlaceholderCandidate, Signal
from masterba.calibration.profile import MAX_BYTES, CalibrationError

MAX_LABEL_CHARS = 30
_HEADING = re.compile(r"^(?:Heading|見出し)\s*([1-9])$")
_BLACK = {"000000"}


def check_docx(path: Path) -> None:
    """Refuse anything that is not a plain, small `.docx` before parsing it."""
    if path.suffix.lower() != ".docx":
        raise CalibrationError("a Word template must be a .docx file (not .docm, .doc or others)")
    if not path.is_file():
        raise CalibrationError(f"{path.name} does not exist")
    if path.stat().st_size > MAX_BYTES:
        raise CalibrationError(f"the template is larger than {MAX_BYTES // 1_000_000} MB")
    if not zipfile.is_zipfile(path):
        raise CalibrationError("the file is not a Word document")


class _Walk:
    def __init__(self) -> None:
        self.found = Collector()
        self.warnings: list[str] = []
        self.headings: list[tuple[int, str]] = []
        self.instructed: set[str] = set()

    @property
    def heading(self) -> str:
        return self.headings[-1][1] if self.headings else ""

    @property
    def path(self) -> str:
        return " > ".join(text for _, text in self.headings)

    def push(self, level: int, text: str) -> None:
        while self.headings and self.headings[-1][0] >= level:
            self.headings.pop()
        self.headings.append((level, text))

    def text_signals(self, where: str, text: str, label: str) -> None:
        """Explicit tags and marker text in one paragraph or cell."""
        for index, name in enumerate(tags(text)):
            at = where if index == 0 else f"{where}:{name}"
            self.found.add(at, Signal.EXPLICIT_TAG, label=name, sample=text, context=self.path)
        if has_marker(text):
            self.found.add(where, Signal.MARKER_TEXT, label=label, sample=text, context=self.path)


def _coloured(run: Any) -> bool:
    font = run.font
    if font.highlight_color is not None:
        return True
    color = font.color
    if color is None or color.type is None:
        return False
    if color.rgb is not None:
        return str(color.rgb).upper() not in _BLACK
    return color.theme_color is not None


def _paragraph(walk: _Walk, paragraph: Paragraph, where: str) -> None:
    text = paragraph.text.strip()
    style = paragraph.style.name if paragraph.style is not None else ""
    heading = _HEADING.match(style or "")
    if heading and text:
        walk.push(int(heading.group(1)), text)
        return
    if not text:
        return
    walk.text_signals(where, text, walk.heading)
    runs = [r.text for r in paragraph.runs]
    for match in TAG.finditer(paragraph.text):
        if not any(match.group(0) in run for run in runs):
            walk.warnings.append(
                f"{where}: the tag {match.group(0)} is split over several runs of the paragraph"
            )
    for run in paragraph.runs:
        if run.text.strip() and _coloured(run):
            walk.found.add(
                where,
                Signal.HIGHLIGHTED_RUN,
                label=walk.heading,
                sample=run.text.strip(),
                context=walk.path,
            )
            break
    if is_instruction(text) and walk.path not in walk.instructed:
        walk.instructed.add(walk.path)
        walk.found.add(
            where,
            Signal.INSTRUCTION_PARAGRAPH,
            label=walk.heading,
            sample=text,
            context=walk.path,
        )


def _unique_cells(row: Any) -> list[Any]:
    seen: set[int] = set()
    cells: list[Any] = []
    for cell in row.cells:
        if id(cell._tc) in seen:
            continue
        seen.add(id(cell._tc))
        cells.append(cell)
    return cells


def _table(walk: _Walk, table: Table, number: int) -> None:
    rows = [_unique_cells(row) for row in table.rows]
    texts = [[cell.text.strip() for cell in row] for row in rows]
    for r, row in enumerate(texts, start=1):
        for c, text in enumerate(row, start=1):
            if text:
                label = row[c - 2] if c > 1 else walk.heading
                walk.text_signals(f"t{number}.r{r}.c{c}", text, label)
    header_only = len(texts) >= 2 and any(texts[0]) and all(not t for row in texts[1:] for t in row)
    if header_only:
        for c, text in enumerate(texts[0], start=1):
            if text:
                walk.found.add(
                    f"t{number}.r1.c{c}", Signal.EMPTY_TABLE, label=text, context=walk.path
                )
        return
    for r, row in enumerate(texts, start=1):
        for c in range(len(row) - 1):
            label, value = row[c], row[c + 1]
            if label and not value and len(label) <= MAX_LABEL_CHARS and not tags(label):
                walk.found.add(
                    f"t{number}.r{r}.c{c + 2}",
                    Signal.EMPTY_VALUE_CELL,
                    label=label.rstrip(":："),
                    context=walk.path,
                )


def _content_controls(walk: _Walk, body: Any) -> None:
    for number, sdt in enumerate(body.iter(qn("w:sdt")), start=1):
        props = sdt.find(qn("w:sdtPr"))
        label = ""
        if props is not None:
            for name in ("w:alias", "w:tag"):
                node = props.find(qn(name))
                if node is not None and node.get(qn("w:val")):
                    label = str(node.get(qn("w:val")))
                    break
        content = sdt.find(qn("w:sdtContent"))
        text = "".join(t.text or "" for t in content.iter(qn("w:t"))) if content is not None else ""
        walk.found.add(
            f"sdt{number}", Signal.CONTENT_CONTROL, label=label, sample=text.strip(), context=""
        )


def docx_candidates(path: Path) -> tuple[list[PlaceholderCandidate], list[str]]:
    """Candidates and warnings of a Word template, body in document order."""
    check_docx(path)
    try:
        document: Any = docx.Document(str(path))
    except Exception as exc:  # python-docx raises many types on corrupt files
        raise CalibrationError(f"the document cannot be read: {exc}") from exc
    walk = _Walk()
    body = document.element.body
    paragraphs = tables = 0
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraphs += 1
            _paragraph(walk, Paragraph(child, document), f"p{paragraphs}")
        elif tag == "tbl":
            tables += 1
            _table(walk, Table(child, document), tables)
    _content_controls(walk, body)
    return walk.found.candidates(), list(dict.fromkeys(walk.warnings))
