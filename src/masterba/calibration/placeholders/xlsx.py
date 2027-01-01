"""Placeholder candidates of an Excel template (spec 58 section 4); no model, no macro."""

from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from masterba.calibration.models import ListMap, MappingDraft, TableMap
from masterba.calibration.placeholders.collect import Collector
from masterba.calibration.placeholders.markers import has_marker, tags
from masterba.calibration.placeholders.models import PlaceholderCandidate, Signal
from masterba.calibration.profile import (
    PROFILE_COLUMNS,
    PROFILE_ROWS,
    heuristic_draft,
    profile_workbook,
)
from masterba.models.enums import DocType

MAX_LABEL_CHARS = 30
_WHITE = {"FFFFFFFF", "00FFFFFF", "FFFFFF"}


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _filled(cell: Any) -> bool:
    fill = cell.fill
    if fill is None or fill.fill_type != "solid":
        return False
    color = fill.fgColor
    if color is None:
        return False
    if color.type == "rgb":
        return str(color.rgb).upper() not in _WHITE
    return color.type in {"theme", "indexed"} and not (
        color.type == "indexed" and color.indexed in {9, 64}
    )


def _bordered(cell: Any) -> bool:
    border = cell.border
    return border is not None and any(
        getattr(border, side) is not None and getattr(border, side).style is not None
        for side in ("left", "right", "top", "bottom")
    )


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", ""))
    except ValueError:
        return False
    return True


def _merge_end(ws: Worksheet, row: int, column: int) -> int:
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= column <= rng.max_col:
            return int(rng.max_col)
    return column


def _merged_inner(ws: Worksheet, row: int, column: int) -> bool:
    """True for a cell covered by a merge that does not start there."""
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= column <= rng.max_col:
            return (row, column) != (rng.min_row, rng.min_col)
    return False


def _label_of(ws: Worksheet, row: int, column: int) -> str:
    for left in range(column - 1, 0, -1):
        text = _text(ws.cell(row=row, column=left).value)
        if text:
            return text
    for up in range(row - 1, 0, -1):
        text = _text(ws.cell(row=up, column=column).value)
        if text:
            return text
    return ""


def _table_rows(draft: MappingDraft) -> dict[str, int]:
    """Per sheet, the header row of its first table: rows from there down are the table."""
    rows: dict[str, int] = {}
    tables: list[TableMap | ListMap] = [*draft.tables, *draft.lists]
    for table in tables:
        rows[table.sheet] = min(rows.get(table.sheet, table.header_row), table.header_row)
    return rows


def xlsx_candidates(
    path: Path, doc_type: DocType
) -> tuple[list[PlaceholderCandidate], list[str], MappingDraft]:
    """Candidates, warnings and the calibration draft they were found with."""
    profile = profile_workbook(path, doc_type)  # checks the file first (spec 09 section 2)
    draft = heuristic_draft(profile, doc_type, path)
    wb: Any = load_workbook(path, data_only=False, keep_vba=False)
    found = Collector()
    mapped: set[tuple[str, str | None]] = {
        (t.sheet, c.col) for t in draft.tables for c in t.columns if c.field is not None
    }
    mapped |= {(t.sheet, t.numbering) for t in draft.tables if t.numbering}
    bound = {(h.sheet, h.cell) for h in draft.headers}
    for table in draft.tables:
        ws = wb[table.sheet]
        for column in table.columns:
            if column.field is not None:
                continue
            first = _text(ws[f"{column.col}{table.first_row}"].value)
            found.add(
                f"{table.sheet}!{column.col}{table.header_row}",
                Signal.UNMAPPED_COLUMN,
                label=column.header,
                sample=first,
                context=table.sheet,
            )
    starts = _table_rows(draft)
    for ws in wb.worksheets:
        _scan_sheet(ws, found, starts.get(ws.title), mapped, bound)
    return found.candidates(), list(draft.warnings), draft


def _scan_sheet(
    ws: Worksheet,
    found: Collector,
    table_start: int | None,
    mapped: set[tuple[str, str | None]],
    bound: set[tuple[str, str]],
) -> None:
    last_row = min(ws.max_row, PROFILE_ROWS)
    last_col = min(ws.max_column, PROFILE_COLUMNS)
    for row in range(1, last_row + 1):
        in_table = table_start is not None and row >= table_start
        for column in range(1, last_col + 1):
            letter = get_column_letter(column)
            cell = ws.cell(row=row, column=column)
            text = _text(cell.value)
            where = f"{ws.title}!{letter}{row}"
            if ((ws.title, letter) in mapped and in_table) or (ws.title, f"{letter}{row}") in bound:
                continue
            for name in tags(text):
                found.add(where, Signal.EXPLICIT_TAG, label=name, sample=text, context=ws.title)
            if text and has_marker(text):
                label = _label_of(ws, row, column)
                found.add(where, Signal.MARKER_TEXT, label=label, sample=text, context=ws.title)
            if in_table or _merged_inner(ws, row, column):
                continue
            if (not text or has_marker(text)) and _filled(cell):
                label = _label_of(ws, row, column)
                found.add(where, Signal.FILL_COLOR, label=label, sample=text, context=ws.title)
            if text and len(text) <= MAX_LABEL_CHARS and not _is_number(text) and not tags(text):
                _label_pair(ws, row, column, text, cell, found, bound)


def _label_pair(
    ws: Worksheet,
    row: int,
    column: int,
    text: str,
    cell: Any,
    found: Collector,
    bound: set[tuple[str, str]],
) -> None:
    target = _merge_end(ws, row, column) + 1
    value = ws.cell(row=row, column=target)
    if _text(value.value):
        return
    address = f"{get_column_letter(target)}{row}"
    if (ws.title, address) in bound:
        return
    if not (text.endswith((":", "：")) or _filled(cell) or _bordered(value)):
        return
    found.add(
        f"{ws.title}!{address}",
        Signal.EMPTY_VALUE_CELL,
        label=text.rstrip(":："),
        context=ws.title,
    )
