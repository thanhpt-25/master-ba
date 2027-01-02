"""Spec 61: merged data cells, stacked tables, a sheet per item, two-row headers."""

import json
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from factories import make_document
from masterba.calibration.profile import heuristic_draft, profile_workbook
from masterba.models import BasicDesignContent, BasicDesignItem, BrdContent
from masterba.models.enums import BasicDesignKind, DocType, SectionKey
from masterba.models.payloads import DocumentSection, ItemField
from masterba.rendering import InvalidTemplateError
from masterba.rendering.engine import render_document, sheet_title
from masterba.rendering.template import load_template

BD = DocType.BASIC_DESIGN
DOC = "DOC-BASIC_DESIGN-0001"


def _active(wb: Workbook) -> Worksheet:
    ws = wb.active
    assert isinstance(ws, Worksheet)
    return ws


def _item(i: int, kind: BasicDesignKind, name: str, fields: int = 0) -> BasicDesignItem:
    return BasicDesignItem(
        item_id=f"{DOC}#item.{i}",
        kind=kind,
        name=name,
        description=f"{name} の説明",
        data_fields=[
            ItemField(name=f"項目{n}", role="入力", data_type="文字", length="10", required=True)
            for n in range(1, fields + 1)
        ],
    )


def _content() -> BasicDesignContent:
    screens = [_item(n, BasicDesignKind.SCREEN, f"画面{n}", fields=n) for n in (1, 2, 3)]
    functions = [_item(n, BasicDesignKind.FUNCTION, f"機能{n}") for n in (4, 5)]
    section = DocumentSection(key=SectionKey.IT_VIEWPOINTS, body="観点です", sources=["REQ-0001"])
    return BasicDesignContent(items=[*screens, *functions], sections=[section])


def _template(
    tmp_path: Path, wb: Workbook, bindings: dict[str, Any], sheets: dict[str, str]
) -> Path:
    folder = tmp_path / "set"
    folder.mkdir(exist_ok=True)
    wb.save(folder / "BASIC_DESIGN.xlsx")
    definition = {
        "company_id": "acme",
        "doc_type": "BASIC_DESIGN",
        "source": "calibrated_from_sample",
        "sheet_map": sheets,
        "cell_bindings": bindings,
        "validation_rules": [],
    }
    path = folder / "BASIC_DESIGN.template.json"
    path.write_text(json.dumps(definition, ensure_ascii=False), encoding="utf-8")
    return path


def _render(path: Path, content: Any = None, tmp: Path | None = None) -> Workbook:
    template = load_template(path)
    doc = make_document(BD)
    wb = render_document(doc, content or _content(), template)
    out = (tmp or path.parent) / "out.xlsx"
    wb.save(out)
    return load_workbook(out)


def test_a_merged_data_cell_is_merged_on_every_row(tmp_path: Path) -> None:
    wb = Workbook()
    ws = _active(wb)
    ws.title = "一覧"
    ws["A1"], ws["B1"], ws["D1"] = "No", "名称", "説明"
    ws.merge_cells("D1:F1")
    ws.merge_cells("D2:F2")
    bindings = {
        "tables": [
            {
                "sheet": "t1",
                "start_row": 2,
                "numbering": {"column": "A"},
                "columns": [{"col": "B", "field": "name"}, {"col": "D", "field": "description"}],
            }
        ]
    }
    out = _render(_template(tmp_path, wb, bindings, {"t1": "一覧"}))["一覧"]
    merged = {str(r) for r in out.merged_cells.ranges}
    assert {"D2:F2", "D3:F3", "D4:F4", "D6:F6"} <= merged
    assert out["D6"].value == "機能5 の説明" and out["A6"].value == 5

    ws.merge_cells("D3:F3")  # a shell merged on every row is not merged twice
    again = _render(_template(tmp_path, wb, bindings, {"t1": "一覧"}))["一覧"]
    refs = [str(r) for r in again.merged_cells.ranges]
    assert refs.count("D3:F3") == 1


def _stacked(tmp_path: Path, second_row: int = 6) -> Path:
    wb = Workbook()
    ws = _active(wb)
    ws.title = "設計"
    ws["A2"], ws["B2"] = "画面ID", "画面名"
    ws["A5"], ws["B5"] = "機能ID", "機能名"
    ws["A8"] = "結合テスト観点"
    ws.merge_cells("A9:D9")
    ws.row_dimensions[8].height = 30
    bindings = {
        "tables": [
            {
                "sheet": "s",
                "start_row": 3,
                "where": {"kind": "screen"},
                "columns": [{"col": "A", "field": "$code"}, {"col": "B", "field": "name"}],
            },
            {
                "sheet": "s",
                "start_row": second_row,
                "where": {"kind": "function"},
                "columns": [{"col": "A", "field": "$code"}, {"col": "B", "field": "name"}],
            },
        ],  # fmt: skip
        "sections": [{"sheet": "s", "key": "it_viewpoints", "body_cell": "A9"}],
    }
    return _template(tmp_path, wb, bindings, {"s": "設計"})


def test_stacked_tables_make_room_instead_of_writing_over_each_other(tmp_path: Path) -> None:
    out = _render(_stacked(tmp_path))["設計"]
    column_a = [out.cell(row=r, column=1).value for r in range(1, 13)]
    names = [out.cell(row=r, column=2).value for r in range(1, 13)]
    assert names[2:5] == ["画面1", "画面2", "画面3"]
    assert column_a[6] == "機能ID" and names[6] == "機能名"
    assert names[7:9] == ["機能4", "機能5"]
    assert column_a[10] == "結合テスト観点" and out.row_dimensions[11].height == 30
    assert out["A12"].value == "観点です"
    assert "A12:D12" in {str(r) for r in out.merged_cells.ranges}


def test_tables_of_one_sheet_may_not_start_on_the_same_row(tmp_path: Path) -> None:
    with pytest.raises(InvalidTemplateError, match="start on row 3"):
        load_template(_stacked(tmp_path, second_row=3))


def _item_sheets(tmp_path: Path, where: dict[str, str] | None = None) -> Path:
    wb = Workbook()
    ws = _active(wb)
    ws.title = "表紙"
    pattern = wb.create_sheet("画面定義")
    wb.create_sheet("改版履歴")
    pattern["A1"], pattern["A2"] = "画面ID", "画面名"
    pattern["A5"], pattern["B5"], pattern["C5"] = "No", "項目名", "型"
    bindings = {
        "header": [{"sheet": "c", "cell": "B1", "source": "$document.id"}],
        "item_sheets": [
            {
                "sheet": "p",
                "where": where if where is not None else {"kind": "screen"},
                "cells": [{"cell": "B1", "field": "$code"}, {"cell": "B2", "field": "name"}],
                "fields": {
                    "start_row": 6,
                    "numbering": {"column": "A"},
                    "columns": [{"col": "B", "field": "name"}, {"col": "C", "field": "data_type"}],
                },
            }
        ],
    }
    return _template(tmp_path, wb, bindings, {"c": "表紙", "p": "画面定義", "h": "改版履歴"})


def test_each_screen_gets_its_own_sheet_named_by_its_code(tmp_path: Path) -> None:
    out = _render(_item_sheets(tmp_path))
    assert out.sheetnames == ["表紙", "SCR-0001", "SCR-0002", "SCR-0003", "改版履歴"]
    third = out["SCR-0003"]
    assert third["B2"].value == "画面3" and third["A5"].value == "No"
    assert [third.cell(row=r, column=2).value for r in (6, 7, 8, 9)] == [
        "項目1",
        "項目2",
        "項目3",
        None,
    ]
    assert third["A8"].value == 3 and out["SCR-0001"]["B7"].value is None


def test_with_no_matching_item_the_pattern_sheet_stays(tmp_path: Path) -> None:
    out = _render(_item_sheets(tmp_path, where={"kind": "interface"}))
    assert "画面定義" in out.sheetnames and out["画面定義"]["B1"].value is None


def test_sheet_names_follow_excels_rules() -> None:
    used: set[str] = {"表紙"}
    assert sheet_title("a/b:c*d?[e]", used) == "a_b_c_d__e_"
    long = "x" * 40
    assert sheet_title(long, used) == "x" * 31
    assert sheet_title(long, used) == "x" * 27 + " (2)"
    assert sheet_title("", used) == "item"
    assert sheet_title("表紙", used) == "表紙 (2)"


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"cells": [{"cell": "B1", "field": "ghost"}]}, "field 'ghost'"),
        ({"sheet": "c"}, "already used"),
        ({"sheet": "zz"}, "not in sheet_map"),
        ({"title": "ghost"}, "title field"),
        ({"where": {"ghost": "x"}}, "where field"),
        ({"cells": [{"cell": "B1", "field": "name", "value_map": "nope"}]}, "value_map"),
    ],
)
def test_a_wrong_item_sheet_is_refused(
    tmp_path: Path, change: dict[str, Any], problem: str
) -> None:
    path = _item_sheets(tmp_path)
    data = json.loads(path.read_text("utf-8"))
    data["cell_bindings"]["item_sheets"][0].update(change)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(InvalidTemplateError, match=problem):
        load_template(path)


def test_a_fields_table_needs_a_design_type(tmp_path: Path) -> None:
    from masterba.rendering.bindings import Bindings, validate_bindings

    path = _item_sheets(tmp_path, where={})
    data = json.loads(path.read_text("utf-8"))
    data["cell_bindings"]["item_sheets"][0]["cells"] = [{"cell": "B2", "field": "title"}]
    bindings = Bindings.model_validate(data["cell_bindings"])
    with pytest.raises(InvalidTemplateError, match=r"has no item fields"):
        validate_bindings(bindings, DocType.BRD, data["sheet_map"])
    assert BrdContent(items=[]).items == []


def test_a_two_row_header_is_read_with_its_lower_row(tmp_path: Path) -> None:
    wb = Workbook()
    ws = _active(wb)
    ws.title = "基本設計一覧"
    ws["A1"] = "基本設計書"
    ws["A3"], ws["B3"], ws["C3"], ws["E3"] = "No", "項目ID", "内容", "名称"
    for column in ("A", "B", "E"):
        ws.merge_cells(f"{column}3:{column}4")
    ws.merge_cells("C3:D3")
    ws["C4"], ws["D4"] = "種別", "説明"
    ws.merge_cells("F5:H5")
    ws["B5"], ws["C5"], ws["D5"], ws["E5"] = "x", "screen", "y", "z"
    path = tmp_path / "sample.xlsx"
    wb.save(path)
    profile = profile_workbook(path, BD)
    (sheet,) = profile.sheets
    assert sheet.header_row == 4 and sheet.is_table
    assert not any("span two rows" in w or "merged cells" in w for w in sheet.warnings)
    draft = heuristic_draft(profile, BD, path)
    (table,) = draft.tables
    assert (table.header_row, table.first_row, table.numbering) == (4, 5, "A")
    assert {c.header: c.field for c in table.columns} == {
        "項目ID": "item_id",
        "種別": "kind",
        "説明": "description",
        "名称": "name",
    }


def test_merges_over_several_data_rows_are_still_reported(tmp_path: Path) -> None:
    wb = Workbook()
    ws = _active(wb)
    ws["A1"], ws["B1"], ws["C1"] = "項目ID", "名称", "説明"
    ws.merge_cells("C2:C3")
    path = tmp_path / "sample.xlsx"
    wb.save(path)
    (sheet,) = profile_workbook(path, BD).sheets
    assert any("over several data rows" in w for w in sheet.warnings)
