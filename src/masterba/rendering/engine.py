"""Render a stored document into a workbook (spec 02 sections 1-3). No I/O besides the shell."""

import re
from collections.abc import Sequence
from copy import copy
from enum import Enum
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.drawing.image import Image as SheetImage
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.worksheet import Worksheet

from masterba.models import (
    PAYLOAD_BY_TYPE,
    BasicDesignItem,
    DetailDesignItem,
    Document,
    DocumentDiagram,
    Payload,
    PayloadItem,
    TestSpecContent,
    payload_diagrams,
    payload_items,
    payload_sections,
)
from masterba.models.enums import ItemStatus
from masterba.models.payloads import FACET_LABELS
from masterba.rendering.bindings import (
    CODE_FIELD,
    DETAILS_FIELD,
    HEADER_SOURCES,
    VERIFIES_NAME_FIELD,
    Bindings,
    ListBinding,
    MaxCellLength,
    NonEmptyTable,
    TableBinding,
    template_key,
)
from masterba.rendering.catalog import DIAGRAM_NOTE, HEADER_ROW, SCREEN_FLOW_NOTE
from masterba.rendering.codes import display_code
from masterba.rendering.context import (
    DIAGRAM_SHEETS,
    DIAGRAM_TITLES,
    EMPTY_CONTEXT,
    DiagramImage,
    FieldRow,
    RenderContext,
)
from masterba.rendering.diagram_images import SCALE, diagram_key, is_drawn
from masterba.rendering.errors import InvalidTemplateError, RenderValidationError
from masterba.rendering.finish import release_workbook
from masterba.rendering.formatting import CellValue, format_value
from masterba.rendering.template import ResolvedTemplate


def _put(ws: Worksheet, ref: str, value: CellValue) -> None:
    cell: Any = ws[ref]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # never let Excel parse user text as a formula


_SIDE = Side(style="thin", color="808080")
GRID = Border(left=_SIDE, right=_SIDE, top=_SIDE, bottom=_SIDE)
_WRAP_TOP = Alignment(wrap_text=True, vertical="top")


def _has_border(cell: Cell) -> bool:
    border = cell.border
    sides = (getattr(border, side, None) for side in ("left", "right", "top", "bottom"))
    return any(side is not None and side.style for side in sides)


def _frame_header(ws: Worksheet, ref: str) -> None:
    """Border a bare label/value pair: a header cell with no border whose left cell is a label.

    A cell without a label to its left (a cover title) or with any border (an underline) is
    left as the template designed it (spec 28 section 2).
    """
    cell: Any = ws[ref]
    if cell.column == 1 or _has_border(cell):
        return
    label: Any = ws.cell(row=cell.row, column=cell.column - 1)
    if not isinstance(label.value, str) or not label.value.strip():
        return
    cell.border = GRID
    if not _has_border(label):
        label.border = GRID


DATE_FIELDS = frozenset({"date", "approved_on", "asked_on"})
DATE_WIDTH = 11.0
DEFAULT_WIDTH = 8.43


def _fit_label(ws: Worksheet, ref: str) -> None:
    """Shrink a label left of a header cell when it is wider than its column (spec 28)."""
    cell: Any = ws[ref]
    if cell.column == 1:
        return
    label: Any = ws.cell(row=cell.row, column=cell.column - 1)
    if not isinstance(label.value, str):
        return
    letter = label.column_letter
    known = letter in ws.column_dimensions  # reading creates a dimension, so look first
    width = (ws.column_dimensions[letter].width if known else None) or DEFAULT_WIDTH
    if _display_width(label.value) + 1 > width:
        label.alignment = Alignment(
            horizontal=label.alignment.horizontal,
            vertical=label.alignment.vertical or "center",
            shrink_to_fit=True,
        )


def _date_widths(ws: Worksheet, table: TableBinding | ListBinding) -> None:
    """A date column at least wide enough for YYYY/MM/DD on one line."""
    for column in table.columns:
        if column.field in DATE_FIELDS:
            dimension = ws.column_dimensions[column.col]
            dimension.width = max(dimension.width or DEFAULT_WIDTH, DATE_WIDTH)


def _matches(item: PayloadItem, where: dict[str, str]) -> bool:
    for key, expected in where.items():
        actual = getattr(item, key)
        if (actual.value if isinstance(actual, Enum) else str(actual)) != expected:
            return False
    return True


def field_rows(content: Payload) -> list[FieldRow]:
    """項目定義: every item field of every active design item, in item order (spec 33)."""
    rows: list[FieldRow] = []
    for item in payload_items(content):
        if item.status is not ItemStatus.ACTIVE:
            continue
        if not isinstance(item, BasicDesignItem | DetailDesignItem):
            continue
        for no, f in enumerate(item.data_fields, start=1):
            rows.append(
                FieldRow(
                    item=item.item_id,
                    code=display_code(item),
                    item_name=item.name,
                    no=no,
                    name=f.name,
                    role=f.role or None,
                    data_type=f.data_type or None,
                    length=f.length or None,
                    required="○" if f.required else None,
                    rule=f.rule or None,
                )
            )
    return rows


def details_text(item: object) -> str | None:
    """`$details`: the facets as 【label】 headings with their bodies, in label order."""
    facets = getattr(item, "facets", None) or []
    by_key = {f.key: f.body.strip() for f in facets}
    blocks = [f"【{label}】\n{by_key[key]}" for key, label in FACET_LABELS.items() if key in by_key]
    return "\n".join(blocks) or None


def _list_rows(source: str, content: Payload, context: RenderContext) -> Sequence[object]:
    if source == "$fields":
        return field_rows(content)
    if source == "$revisions":
        return context.revisions
    if source == "$trace":
        return context.trace
    if source == "$questions":
        return context.questions
    return content.exclusions if isinstance(content, TestSpecContent) else ()


def field_value(row: object, name: str, context: RenderContext) -> object:
    """A row's field, or a derived item field (`$code`, `$verifies_name`, spec 27)."""
    if name == CODE_FIELD and isinstance(row, PayloadItem):
        return display_code(row)
    if name == DETAILS_FIELD:
        return details_text(row)
    if name == VERIFIES_NAME_FIELD:
        verifies = getattr(row, "verifies", None) or []
        return context.names.get(verifies[0]) if verifies else None
    if (key := template_key(name)) is not None:
        return (getattr(row, "template_fields", None) or {}).get(key) or None
    return getattr(row, name)


# A merged section cell does not grow with its text in Excel, so its height is set from the
# text: about this many half-width characters fit on one line of the merged width.
SECTION_LINE_WIDTH = 120
LINE_HEIGHT = 15
MAX_ROW_HEIGHT = 409


def _display_width(text: str) -> int:
    return sum(1 if ord(ch) < 0x2E80 else 2 for ch in text)


def text_height(text: str | None) -> float | None:
    """Row height (points) for `text` in a merged section cell; None keeps the default."""
    if not text:
        return None
    lines = sum(max(1, -(-_display_width(line) // SECTION_LINE_WIDTH)) for line in text.split("\n"))
    return float(min(MAX_ROW_HEIGHT, lines * LINE_HEIGHT + 6))


def _row_merges(ws: Worksheet, row: int) -> list[tuple[int, int]]:
    """Column spans merged within `row` alone (spec 61 section 3)."""
    return sorted(
        (r.min_col, r.max_col)
        for r in ws.merged_cells.ranges
        if r.min_row == r.max_row == row and r.max_col > r.min_col
    )


def _merge_row(ws: Worksheet, row: int, spans: Sequence[tuple[int, int]]) -> None:
    merged = {str(r) for r in ws.merged_cells.ranges}
    for first, last in spans:
        ref = f"{get_column_letter(first)}{row}:{get_column_letter(last)}{row}"
        if ref not in merged:
            ws.merge_cells(ref)


def insert_rows(ws: Worksheet, at: int, count: int) -> None:
    """Insert `count` rows before row `at`, moving cells, merges and row heights below it."""
    if count <= 0:
        return
    moved = [r for r in ws.merged_cells.ranges if r.min_row >= at]
    for merged in moved:
        ws.merged_cells.remove(merged)
    heights = {n: d.height for n, d in list(ws.row_dimensions.items()) if n >= at and d.height}
    ws.insert_rows(at, count)
    for n in sorted(heights, reverse=True):
        ws.row_dimensions[n].height = None
    for n, height in heights.items():
        ws.row_dimensions[n + count].height = height
    for merged in moved:
        merged.shift(0, count)
        ws.merge_cells(str(merged))


def _render_table(
    ws: Worksheet,
    table: TableBinding | ListBinding,
    rows: Sequence[object],
    value_maps: dict[str, dict[str, str]],
    context: RenderContext,
) -> tuple[int, int]:
    """Write one table; return (row count, longest text length)."""
    columns = [c.col for c in table.columns]
    if table.numbering is not None:
        columns.append(table.numbering.column)
    spans = _row_merges(ws, table.start_row)
    for first, last in spans:  # a merged data cell keeps its borders on every row
        columns += [get_column_letter(c) for c in range(first + 1, last + 1)]
    columns = list(dict.fromkeys(columns))
    styles = {col: copy(ws[f"{col}{table.start_row}"]._style) for col in columns}
    _date_widths(ws, table)
    # A first data row without borders still prints as a grid (spec 28 section 2).
    bare = {col for col in columns if not _has_border(ws[f"{col}{table.start_row}"])}
    longest = 0
    for offset, item in enumerate(rows):
        row = table.start_row + offset
        for col in columns:
            cell: Any = ws[f"{col}{row}"]
            cell._style = copy(styles[col])
            if col in bare:
                cell.border = GRID
                cell.alignment = _WRAP_TOP
        if offset and spans:
            _merge_row(ws, row, spans)
        if table.numbering is not None:
            _put(ws, f"{table.numbering.column}{row}", offset + 1)
        for column in table.columns:
            if column.field is None:
                continue
            value_map = value_maps[column.value_map] if column.value_map else None
            raw = field_value(item, column.field, context)
            value = format_value(column.field, raw, value_map)
            _put(ws, f"{column.col}{row}", value)
            if isinstance(value, str):
                longest = max(longest, len(value))
    return len(rows), longest


def _fit_merged(ws: Worksheet, ref: str, text: str | None) -> None:
    """Size the row of a merged cell to its text; a plain cell grows by itself in Excel."""
    if not any(ref in merged for merged in ws.merged_cells.ranges):
        return
    height = text_height(text)
    if height is not None:
        ws.row_dimensions[ws[ref].row].height = height


DIAGRAM_SHEET = "図一覧"
DIAGRAM_SHEET_NOTE = (
    "図は Markdown 版で描画されます（Mermaid 記法）。画面イメージはテキストで記載しています。"
)
DIAGRAM_SHEET_PICTURES_NOTE = (
    "図の画像は各シートに掲載しています。以下は図の記述（Mermaid 記法）です。"
    "画面イメージはテキストで記載しています。"
)
DIAGRAM_COLUMNS = (("No.", 6), ("種類", 16), ("図名", 28), ("対象", 22), ("記述", 90))
DIAGRAM_HEADER_ROW = 4


def _refs(diagram: DocumentDiagram, context: RenderContext) -> str:
    return "\n".join(context.codes.get(ref, ref) for ref in diagram.refs)


def _picture(diagram: DocumentDiagram, context: RenderContext) -> DiagramImage | None:
    if not is_drawn(diagram):
        return None
    return context.images.get(diagram_key(diagram.kind, diagram.source))


def _diagram_sheet(wb: Workbook, content: Payload, context: RenderContext) -> None:
    """図一覧: the agent-drawn diagrams as source text (spec 31 section 6.4); none, no sheet."""
    diagrams = payload_diagrams(content)
    if not diagrams:
        return
    ws = wb.create_sheet(DIAGRAM_SHEET)
    _put(ws, "A1", DIAGRAM_SHEET)
    ws["A1"].font = Font(bold=True, size=14)
    drawn = any(_picture(d, context) for d in diagrams)
    _put(ws, "A2", DIAGRAM_SHEET_PICTURES_NOTE if drawn else DIAGRAM_SHEET_NOTE)
    for col, (header, width) in enumerate(DIAGRAM_COLUMNS, start=1):
        cell: Any = ws.cell(row=DIAGRAM_HEADER_ROW, column=col)
        _put(ws, cell.coordinate, header)
        cell.font = Font(bold=True)
        cell.border = GRID
        ws.column_dimensions[cell.column_letter].width = width
    for number, diagram in enumerate(diagrams, start=1):
        row = DIAGRAM_HEADER_ROW + number
        values: tuple[CellValue, ...] = (
            number,
            DIAGRAM_TITLES[diagram.kind],
            diagram.title,
            _refs(diagram, context),
            diagram.source,
        )
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col)
            _put(ws, cell.coordinate, value)
            cell.border = GRID
            cell.alignment = _WRAP_TOP
        lines = diagram.source.count("\n") + 1
        ws.row_dimensions[row].height = float(min(MAX_ROW_HEIGHT, lines * LINE_HEIGHT + 6))


# Pictures (spec 34 section 3): shown at their CSS size, scaled down so that a picture is at
# most as wide as the sheet (or 960 pixels) and fits on one A4 landscape page printed one page
# wide (spec 28).
PICTURE_MAX_WIDTH = 960
PAGE_RATIO = 0.6  # printable height over printable width of A4 landscape, with some room
ROW_PIXELS = 20  # a default row (15 points)
NOTE_SHEET_ROWS = HEADER_ROW  # header band and note: a sheet this short holds no table
SHELL_NOTES = frozenset({DIAGRAM_NOTE, SCREEN_FLOW_NOTE})
SEE_BELOW = "（下図参照）"


def _sheet_pixels(ws: Worksheet) -> float:
    """The printed width of the used columns, in pixels."""
    total = 0.0
    for col in range(1, ws.max_column + 1):
        letter = get_column_letter(col)
        known = letter in ws.column_dimensions  # reading creates a dimension, so look first
        width = (ws.column_dimensions[letter].width if known else None) or DEFAULT_WIDTH
        total += width * 7 + 5
    return total


def _rows_pixels(ws: Worksheet, first: int, last: int) -> float:
    """The height of rows `first` to `last`, in pixels."""
    total = 0.0
    for row in range(first, last + 1):
        known = row in ws.row_dimensions
        height = ws.row_dimensions[row].height if known else None
        total += height * 4 / 3 if height else ROW_PIXELS
    return total


def _title_rows(ws: Worksheet) -> tuple[int, int] | None:
    rows = ws.print_title_rows
    if not rows:
        return None
    first, _, last = rows.replace("$", "").partition(":")
    return int(first), int(last or first)


def picture_size(image: DiagramImage, sheet_px: float, top_px: float) -> tuple[int, int]:
    """Display size of a picture whose top is `top_px` below the top of its printed page."""
    width, height = image.width / SCALE, image.height / SCALE
    factor = min(1.0, max(sheet_px, PICTURE_MAX_WIDTH) / width)
    page = max(sheet_px, width * factor)
    if height * factor > page * PAGE_RATIO - top_px:
        # Too tall for the page: fit it within the sheet's own width, whose page is fixed.
        room = max(sheet_px * PAGE_RATIO - top_px, ROW_PIXELS)
        factor = min(factor, sheet_px / width, room / height)
    return max(1, round(width * factor)), max(1, round(height * factor))


class _PngImage(SheetImage):
    """A PNG picture from bytes; openpyxl's own class needs Pillow only to read the size."""

    def __init__(self, image: DiagramImage, width: int, height: int) -> None:
        self.ref = None
        self.format = "png"
        self.width = width
        self.height = height
        self._png = image.png

    def _data(self) -> bytes:
        return self._png


def _fix_row_heights(ws: Worksheet) -> None:
    """Give rows with wrapped text an explicit height before pictures are anchored below them.

    A picture is anchored to a cell, but some viewers (LibreOffice) place it from the row
    heights saved in the file, before rows grow to fit their text, so it would cover text.
    """
    widths: dict[int, float] = {}
    for row in ws.iter_rows():
        number = int(row[0].row or 0)
        if number in ws.row_dimensions and ws.row_dimensions[number].height:
            continue
        lines = 1
        for cell in row:
            value: Any = cell.value
            if not isinstance(value, str) or not cell.alignment.wrap_text:
                continue
            column = int(cell.column or 1)
            if column not in widths:
                letter = get_column_letter(column)
                known = letter in ws.column_dimensions
                width = (ws.column_dimensions[letter].width if known else None) or DEFAULT_WIDTH
                widths[column] = max(1.0, width - 1)
            per_line = widths[column]
            count = sum(max(1, -(-_display_width(t) // int(per_line))) for t in value.split("\n"))
            lines = max(lines, count)
        if lines > 1:
            ws.row_dimensions[number].height = float(min(MAX_ROW_HEIGHT, lines * LINE_HEIGHT + 4))


def _replace_notes(ws: Worksheet) -> None:
    for row in ws.iter_rows(max_row=NOTE_SHEET_ROWS):
        for cell in row:
            if cell.value in SHELL_NOTES:
                _put(ws, cell.coordinate, SEE_BELOW)


def _place_pictures(
    wb: Workbook, doc: Document, content: Payload, names: dict[str, str], context: RenderContext
) -> None:
    """Each drawn diagram on the sheet of its kind, captioned, a printed page each."""
    placed = DIAGRAM_SHEETS.get(doc.type, {})
    ends: dict[str, int] = {}  # sheet title to the last row its pictures cover
    for number, diagram in enumerate(payload_diagrams(content), start=1):
        image = _picture(diagram, context)
        if image is None:
            continue
        key = placed.get(diagram.kind)
        sheet = names.get(key) if key else None
        ws = wb[sheet] if sheet in wb.sheetnames else wb[DIAGRAM_SHEET]
        first = ws.title not in ends
        if first:
            _fix_row_heights(ws)
            if ws.title != DIAGRAM_SHEET:
                _replace_notes(ws)
        last = max(ws.max_row, ends.get(ws.title, 0))
        after_note = first and last <= NOTE_SHEET_ROWS and ws.title != DIAGRAM_SHEET
        row = last + 2
        if after_note:
            top = _rows_pixels(ws, 1, row + 2)
        else:
            ws.row_breaks.append(Break(id=last))
            titles = _title_rows(ws)
            top = _rows_pixels(ws, last + 1, row + 2)
            top += _rows_pixels(ws, *titles) if titles else 0.0
        caption = f"図{number}　{DIAGRAM_TITLES[diagram.kind]}：{diagram.title}"
        _put(ws, f"A{row}", caption)
        ws[f"A{row}"].font = Font(bold=True)
        _put(ws, f"A{row + 1}", "対象：" + _refs(diagram, context).replace("\n", "、"))
        picture = _PngImage(image, *picture_size(image, _sheet_pixels(ws), top))
        ws.add_image(picture, f"A{row + 3}")
        ends[ws.title] = row + 3 + -(-picture.height // ROW_PIXELS)


_TITLE_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")
MAX_TITLE = 31


def sheet_title(text: str, used: set[str]) -> str:
    """An Excel sheet name for `text`: allowed characters, at most 31, unique in `used`."""
    base = _TITLE_FORBIDDEN.sub("_", text).strip().strip("'") or "item"
    title = base[:MAX_TITLE]
    number = 2
    while title.lower() in used:
        suffix = f" ({number})"
        title = base[: MAX_TITLE - len(suffix)] + suffix
        number += 1
    used.add(title.lower())
    return title


def _item_sheets(
    wb: Workbook,
    bindings: Bindings,
    names: dict[str, str],
    content: Payload,
    value_maps: dict[str, dict[str, str]],
    context: RenderContext,
) -> int:
    """Copy each pattern sheet once per matching item (spec 61 section 6); the longest text."""
    longest = 0
    active = [i for i in payload_items(content) if i.status is ItemStatus.ACTIVE]
    rows = field_rows(content)
    for binding in bindings.item_sheets:
        pattern = wb[names[binding.sheet]]
        matched = [item for item in active if _matches(item, binding.where)]
        if not matched:
            continue
        used = {name.lower() for name in wb.sheetnames if name != pattern.title}
        position = wb.sheetnames.index(pattern.title)
        for offset, item in enumerate(matched):
            ws = wb.copy_worksheet(pattern)
            ws.title = sheet_title(str(field_value(item, binding.title, context) or ""), used)
            wb.move_sheet(ws, offset=position + offset + 1 - wb.sheetnames.index(ws.title))
            for cell in binding.cells:
                value_map = value_maps[cell.value_map] if cell.value_map else None
                raw = field_value(item, cell.field, context)
                value = format_value(cell.field, raw, value_map)
                _put(ws, cell.cell, value)
                if isinstance(value, str):
                    longest = max(longest, len(value))
            if binding.fields is not None:
                table = ListBinding(
                    sheet=binding.sheet,
                    start_row=binding.fields.start_row,
                    source="$fields",
                    numbering=binding.fields.numbering,
                    columns=binding.fields.columns,
                )
                own = [r for r in rows if r.item == item.item_id]
                _, width = _render_table(ws, table, own, value_maps, context)
                longest = max(longest, width)
        wb.remove(pattern)
    return longest


def render_document(
    doc: Document,
    content: Payload,
    template: ResolvedTemplate,
    context: RenderContext | None = None,
) -> Workbook:
    """Fill the template's shell with `content`; raises `RenderError` subclasses on failure.

    `context` supplies the cover, revision history and traceability (spec 19); without it
    those cells stay empty.
    """
    ctx = context or EMPTY_CONTEXT
    if template.definition.doc_type is not doc.type:
        raise InvalidTemplateError(
            f"template is for {template.definition.doc_type}, not {doc.type}"
        )
    if not isinstance(content, PAYLOAD_BY_TYPE[doc.type]):
        raise RenderValidationError(f"payload {type(content).__name__} does not fit {doc.type}")
    wb = load_workbook(template.shell_path)
    names = template.sheet_map
    missing = sorted(name for name in names.values() if name not in wb.sheetnames)
    if missing:
        raise InvalidTemplateError(f"shell {template.shell_path.name} lacks sheets {missing}")
    try:
        value_maps = template.bindings.value_maps
        for head in template.bindings.header:
            raw = HEADER_SOURCES[head.source](doc, ctx)
            value = format_value(head.source, raw, value_maps.get(head.value_map or ""))
            _put(wb[names[head.sheet]], head.cell, value)
            _frame_header(wb[names[head.sheet]], head.cell)
            _fit_label(wb[names[head.sheet]], head.cell)
        items = payload_items(content)
        counts: dict[str, int] = {}
        longest = 0
        # Sections first: on a sheet of stacked tables they move down with the rows inserted.
        written = {s.key: s for s in payload_sections(content)}
        for binding in template.bindings.sections:
            ws = wb[names[binding.sheet]]
            section = written.get(binding.key)
            body = section.body if section else binding.empty_text
            _put(ws, binding.body_cell, body)
            _fit_merged(ws, binding.body_cell, body)
            longest = max(longest, len(body or ""))
            if binding.sources_cell is not None:
                sources = "\n".join(section.sources) if section else None
                _put(ws, binding.sources_cell, sources)
                _fit_merged(ws, binding.sources_cell, sources)
        filled: list[tuple[TableBinding | ListBinding, Sequence[object]]] = [
            (table, [item for item in items if _matches(item, table.where)])
            for table in template.bindings.tables
        ]
        filled += [
            (listed, _list_rows(listed.source, content, ctx)) for listed in template.bindings.lists
        ]
        per_sheet: dict[str, int] = {}
        for placed, _ in filled:
            per_sheet[placed.sheet] = per_sheet.get(placed.sheet, 0) + 1
        # Spec 61 section 5: tables stacked on one sheet are filled from the lowest up, each
        # making room for its rows, so none writes over the one below it.
        order = sorted(
            filled,
            key=lambda pair: -pair[0].start_row if per_sheet[pair[0].sheet] > 1 else 0,
        )
        for placed, rows in order:
            ws = wb[names[placed.sheet]]
            if per_sheet[placed.sheet] > 1:
                insert_rows(ws, placed.start_row + 1, len(rows) - 1)
            count, width = _render_table(ws, placed, rows, value_maps, ctx)
            if isinstance(placed, TableBinding):
                counts[placed.sheet] = counts.get(placed.sheet, 0) + count
            longest = max(longest, width)
        longest = max(longest, _item_sheets(wb, template.bindings, names, content, value_maps, ctx))
        _diagram_sheet(wb, content, ctx)
        _place_pictures(wb, doc, content, names, ctx)
    except IllegalCharacterError as exc:
        raise RenderValidationError(f"content has a character Excel cannot store: {exc}") from exc
    for rule in template.rules:
        if isinstance(rule, MaxCellLength) and longest > rule.limit:
            raise RenderValidationError(f"a cell has {longest} characters; limit is {rule.limit}")
        if isinstance(rule, NonEmptyTable) and counts.get(rule.table, 0) == 0:
            raise RenderValidationError(f"table {rule.table!r} has no rows")
    return release_workbook(wb)
