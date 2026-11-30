"""Facets and item fields in the workbook, the Markdown and the preview (spec 33 section 6)."""

from pathlib import Path

import pytest

from factories import doc_id, make_basic, make_basic_item, make_document
from masterba.models import BasicDesignContent
from masterba.models.enums import DocType, FacetKey, ItemStatus
from masterba.models.payloads import ItemFacet, ItemField
from masterba.rendering import (
    InvalidTemplateError,
    markdown_document,
    render_document,
    resolve_template,
)
from masterba.rendering.bindings import Bindings, ListBinding, validate_bindings
from masterba.rendering.context import RenderContext
from masterba.rendering.engine import details_text, field_rows
from masterba.rendering.md_template import parse_markdown_template
from masterba.rendering.preview import preview_sheets

TEMPLATES = Path(__file__).parents[2] / "templates"
BASIC = doc_id(DocType.BASIC_DESIGN)


def deep_basic() -> BasicDesignContent:
    screen = make_basic_item(BASIC, 1, "勤怠入力画面").model_copy(
        update={
            "facets": [
                ItemFacet(key=FacetKey.ERRORS, body="承認済みの場合: 登録しない。"),
                ItemFacet(key=FacetKey.EVENTS, body="1. 初期表示\n2. 登録ボタン押下"),
            ],
            "data_fields": [
                ItemField(
                    name="出勤時刻", role="入力", data_type="時刻", length="5", required=True
                ),
                ItemField(name="登録", role="ボタン"),
            ],
        }
    )
    retired = make_basic_item(BASIC, 2, "旧画面").model_copy(
        update={"status": ItemStatus.REMOVED, "data_fields": [ItemField(name="x")]}
    )
    return make_basic(screen, retired)


def test_details_print_facets_in_label_order_and_fields_flatten_active_items() -> None:
    content = deep_basic()
    assert details_text(content.items[0]) == (
        "【画面イベント】\n1. 初期表示\n2. 登録ボタン押下\n"
        "【エラー処理・例外】\n承認済みの場合: 登録しない。"
    )
    assert details_text(make_basic_item(BASIC, 3)) is None
    rows = field_rows(content)
    assert [(r.code, r.no, r.name, r.required) for r in rows] == [
        ("SCR-0001", 1, "出勤時刻", "○"),
        ("SCR-0001", 2, "登録", None),
    ]


def test_the_default_workbook_has_the_details_column_and_the_fields_sheet() -> None:
    template = resolve_template(TEMPLATES, "default", DocType.BASIC_DESIGN)
    wb = render_document(make_document(DocType.BASIC_DESIGN), deep_basic(), template)
    screens = wb["画面一覧"]
    assert screens["E7"].value == "詳細仕様"
    assert str(screens["E8"].value).startswith("【画面イベント】")
    fields = wb["項目定義"]
    row = [c.value for c in fields[8]][:10]
    assert row == [1, "SCR-0001", "勤怠入力画面", 1, "出勤時刻", "入力", "時刻", "5", "○", None]


def test_markdown_and_preview_show_the_same_rows() -> None:
    doc, content = make_document(DocType.BASIC_DESIGN), deep_basic()
    text = markdown_document(doc, content, RenderContext())
    assert "## 項目定義" in text
    assert "| SCR-0001 | 勤怠入力画面 | 1 | 出勤時刻 | 入力 | 時刻 | 5 | ○ |  |" in text
    assert "【画面イベント】<br>1. 初期表示<br>2. 登録ボタン押下<br>【エラー" in text
    sheets = {s["key"]: s for s in preview_sheets(doc, content, RenderContext())}
    assert sheets["fields"]["rows"][1][3] == "登録"
    assert "詳細仕様" in sheets["screens"]["columns"]


@pytest.mark.parametrize("doc_type", [DocType.SRS, DocType.TEST_IT])
def test_item_fields_and_details_belong_to_design_templates_only(doc_type: DocType) -> None:
    listed = ListBinding.model_validate(
        {
            "sheet": "S",
            "start_row": 8,
            "source": "$fields",
            "columns": [{"col": "A", "field": "name"}],
        }
    )
    with pytest.raises(InvalidTemplateError, match=r"has no item fields \(\$fields\)"):
        validate_bindings(Bindings(lists=[listed]), doc_type, {"S": "S"})
    text = "# T\n\n<!-- rows items -->\n| {{$details}} |\n<!-- /rows -->\n"
    with pytest.raises(InvalidTemplateError, match=r"unknown field \$details"):
        parse_markdown_template(text, doc_type)
    fields = "# T\n\n<!-- rows $fields -->\n| {{name}} |\n<!-- /rows -->\n"
    with pytest.raises(InvalidTemplateError):
        parse_markdown_template(fields, doc_type)
