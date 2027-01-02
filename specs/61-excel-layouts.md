# Spec 61: the Excel layouts of customers' templates: merged data cells, two-row headers, stacked tables, a sheet per item

Status: v0.1 (2027-01-02), implemented on synthetic samples. Stage 4 of the plan to generate documents from a customer's own template. Builds on [02-excel-rendering.md](02-excel-rendering.md) (bindings and the renderer), [09-template-calibration.md](09-template-calibration.md) (reading a sample) and [59-template-fields.md](59-template-fields.md) (template fields).

This document is written in English (new documents are English; see `CLAUDE.md`).

## 1. What was found

Japanese SIer workbooks often lay out a design document in ways the renderer of spec 02 could not fill, and calibration (spec 09) says so in warnings and drops them (gap A2 of the feasibility study):

1. **Merged data cells.** A wide column (処理概要 over D:F) is a merge in every data row. The renderer wrote the first row's merge only; the rows below were single cells. Calibration warned "merged cells in the data rows are not supported".
2. **Two-row headers.** A header with a group label over sub-labels (入力チェック over 必須 and 桁数) and other labels merged over both rows. Calibration read one row only ("the header may span two rows; only the lower one is used") and took the second header row for data.
3. **Stacked tables.** Two tables on one sheet (画面一覧 above, 帳票一覧 below, or a revision list above the items). The renderer filled each from its start row, so the upper table overwrote the lower one once it had more rows than the gap. Calibration refused a second table on a sheet.
4. **A sheet per item.** 画面定義書 and interface specifications give each screen its own sheet (a header block with the screen's id and name, then the table of its fields), often named by the screen id.

## 2. Goal and non-goals

Goal: the renderer fills these four layouts from the template definition, without a model and byte-deterministically; calibration reads the first two from a sample. Templates that use none of them render exactly as before.

Non-goals:

- Calibration does not propose stacked tables or sheets per item yet: they are written in the definition (`cell_bindings`), or with `template fields bind` for template fields. A real template will say what calibration should guess.
- No merged cells spanning several data rows (a merge of rows is a layout for one item, section 5); no formulas, data validation lists or pictures in a copied item sheet beyond what `copy_worksheet` keeps.

## 3. Merged data cells (`engine._render_table`)

A merge that covers columns of the **first data row** of a table or list (and that row only) is repeated on every row the renderer writes, with the styles of the first row's cells across the merge (borders on merged cells print). A row already merged that way in the shell (a sample with merges on all its rows) is not merged twice. A column binding names the merge's first column.

Calibration: a merge in the data rows no longer raises a warning when it spans one row; a merge over several data rows still does.

## 4. Two-row headers (`calibration/profile.py`)

After the header row is found (spec 09), the header is **two rows** when a header cell is merged down over the next row, or a header cell merged across columns has sub-labels in the row under it; or the same with the row above. Then each column's label is its text in the lower header row, else the text of the merge that covers it; the table's `header_row` is the lower row and its first data row the row under it. The warning "the header may span two rows" is given only when the rows above look like a header but no merge joins them.

## 5. Stacked tables and lists on one sheet (`engine.render_document`)

When a sheet holds more than one table or list binding, they are filled **from the lowest to the highest**, and a table with `n` rows first inserts `n - 1` rows under its first data row: everything under it moves down (cells, styles, row heights and merged ranges), so the table below keeps its place relative to its own header. A table with one row or none inserts nothing. The sections and header cells are written before the tables, so a section under a table moves with it. A sheet with one table keeps the rule of spec 02 (rows are written over the empty shell rows) and renders as before.

`validate_bindings` refuses two tables or lists of one sheet that start on the same row.

## 6. A sheet per item (`ItemSheetBinding`)

```python
class ItemCell(FrozenModel):
    cell: str                    # A1
    field: str                   # an item field, a derived field ($code, $details ...) or template:<key>
    value_map: str | None = None

class ItemFieldsTable(FrozenModel):  # the item's 項目定義 rows (design types only)
    start_row: int
    numbering: NumberingBinding | None = None
    columns: list[ColumnBinding]     # fields of $fields (name, role, data_type, length, required, rule)

class ItemSheetBinding(FrozenModel):
    sheet: str                   # the key of the pattern sheet in sheet_map
    where: dict[str, str] = {}   # e.g. {"kind": "screen"}
    title: str = "$code"         # the field that names each sheet
    cells: list[ItemCell] = []
    fields: ItemFieldsTable | None = None

class Bindings(FrozenModel):
    ...
    item_sheets: list[ItemSheetBinding] = []
```

For each active item that matches `where`, the pattern sheet is copied (`Workbook.copy_worksheet`: values, styles, merges, widths and heights), placed after the pattern and the copies before it, named by the item's `title` field (cut to 31 characters, the characters Excel refuses replaced, made unique with ` (2)`, ` (3)`), its `cells` filled and its fields table filled with the item's own field rows (merged data cells and the grid of spec 28 apply). The pattern sheet is then removed; with no matching item it stays, empty, so the workbook keeps the layout. `validate_bindings` checks the sheet key, the fields, the `where` fields and that a fields table is used only by a design type. The coverage kinds of spec 29 include the item sheets' fields.

## 7. Layout

```
src/masterba/rendering/bindings.py    ItemCell, ItemFieldsTable, ItemSheetBinding, Bindings.item_sheets, checks
src/masterba/rendering/engine.py      row merges, stacked sheets, item sheets
src/masterba/calibration/profile.py   two-row headers, the warnings
src/masterba/library/coverage.py      kinds of item sheets
tests/rendering/test_layouts.py       synthetic shells for the four layouts
tests/calibration/test_two_row_header.py
```

## 8. Acceptance Criteria

- [x] A table whose first data row merges D:F prints every row merged the same way; a shell merged on all rows is not merged twice.
- [x] A sample with a two-row header (a group label over two sub-labels, other labels merged over both rows) is calibrated with the lower row as the header, the sub-labels and merged labels mapped, and data from the row under it.
- [x] Two tables on one sheet, the upper with more rows than the gap, are filled without overwriting the lower one, which keeps its header; a section under them moves with them; tables starting on the same row are refused.
- [x] A pattern sheet becomes one sheet per matching item, named by its code (unique, at most 31 characters, no forbidden characters), with its cells and its own field rows; the pattern is removed; with no item it stays.
- [x] The default templates and every template without these layouts render the same bytes as before (the existing golden tests pass unchanged).
- [x] `uv run pytest` (coverage >= 80%), `ruff` and `mypy --strict` pass.
- [ ] (OPEN) The owner's real templates (spec 58 section 10): which layouts they use, whether calibration should propose stacked tables and item sheets, and the open criterion "a real sample" of spec 09.

## 9. Live run record and open points

None yet; every check ran on synthetic shells.

1. **Calibration of stacked tables and item sheets.** Spec 09's profile finds one table per sheet and warns about a second block; proposing the second table and recognising a per-item pattern (the same header block on several sheets) waits for real samples.
2. **Rows of one item over several lines.** Some templates give an item two or three rows (a merge of rows per item); a real template will say whether it is needed.
