"""Spec 59 section 3: the template fields of a set, and printing them in Excel and Markdown."""

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from fieldhelpers import SET
from masterba.calibration import CalibrationError
from masterba.calibration import store as calibration
from masterba.calibration.placeholders.models import (
    PlaceholderCandidate,
    PlaceholderClass,
    PlaceholderKind,
    PlaceholderReport,
    Signal,
)
from masterba.library import set_markdown_template
from masterba.library.fields import (
    add_field,
    adopt_report,
    bind_field,
    fields_from_report,
    list_fields,
    remove_field,
)
from masterba.models import TemplateField
from masterba.models.enums import DocType
from masterba.rendering import InvalidTemplateError
from masterba.rendering.md_template import parse_markdown_template, resolve_markdown_template
from masterba.rendering.template import load_template, resolve_template
from masterba.trace_store import ProjectStore, add_document, get_document, latest_documents

BD = DocType.BASIC_DESIGN


def _report(doc_type: DocType = BD) -> PlaceholderReport:
    candidates = [
        PlaceholderCandidate(
            id="C-001",
            location="t1!G9",
            label="担当チーム",
            sample="",
            signals=[Signal.UNMAPPED_COLUMN],
            context="t1",
        ),  # fmt: skip
        PlaceholderCandidate(
            id="C-002",
            location="t1!H9",
            label="期日",
            sample="",
            signals=[Signal.UNMAPPED_COLUMN],
            context="t1",
        ),  # fmt: skip
        PlaceholderCandidate(
            id="C-003",
            location="表紙!C3",
            label="承認印",
            sample="",
            signals=[Signal.EMPTY_VALUE_CELL],
            context="表紙",
        ),  # fmt: skip
    ]
    classes = [
        PlaceholderClass(
            candidate="C-001",
            kind=PlaceholderKind.NEW_CONTENT,
            proposed_key="owner_team",
            value_type="text",
            required=True,
            reason="not written yet",
        ),  # fmt: skip
        PlaceholderClass(
            candidate="C-002",
            kind=PlaceholderKind.NEW_CONTENT,
            proposed_key="due_on",
            value_type="date",
            required=False,
            reason="a date per item",
        ),  # fmt: skip
        PlaceholderClass(candidate="C-003", kind=PlaceholderKind.MANUAL, reason="a stamp"),
    ]
    return PlaceholderReport(
        template="sample.xlsx",
        format="xlsx",
        doc_type=doc_type,
        candidates=candidates,
        classes=classes,
        classified_by="code",
        model=None,
        message=None,
        counts={PlaceholderKind.NEW_CONTENT: 2, PlaceholderKind.MANUAL: 1},
        new_content=2,
        warnings=[],
        notes=[],
    )


def _write_report(tmp_path: Path) -> Path:
    path = tmp_path / "sample.placeholders.json"
    path.write_text(_report().model_dump_json(), encoding="utf-8")
    return path


def test_the_report_gives_its_new_content_fields() -> None:
    fields = fields_from_report(_report())
    assert [(f.key, f.label, f.value_type, f.required) for f in fields] == [
        ("owner_team", "担当チーム", "text", True),
        ("due_on", "期日", "date", False),
    ]


def test_adopting_a_report_adds_the_fields_and_drops_the_confirmation(
    work: Path, tmp_path: Path
) -> None:
    paths = calibration.paths_for(work, SET, BD)
    assert paths.confirmed.exists()
    path, added = adopt_report(work, SET, _write_report(tmp_path), ["owner_team"])
    assert [f.key for f in added] == ["owner_team"]
    assert not paths.confirmed.exists()
    assert [f.key for f in load_template(path).definition.template_fields] == ["owner_team"]
    assert [f.key for f in list_fields(work, SET, BD)] == ["owner_team"]
    with pytest.raises(CalibrationError, match="already has"):
        adopt_report(work, SET, _write_report(tmp_path), ["owner_team"])
    with pytest.raises(CalibrationError, match="no new-content field"):
        adopt_report(work, SET, _write_report(tmp_path), ["stamp"])
    with pytest.raises(CalibrationError, match="not a placeholder report"):
        adopt_report(work, SET, path, None)


def test_the_built_in_set_and_item_fields_are_refused(work: Path) -> None:
    field = TemplateField(key="owner_team", label="x")
    with pytest.raises(CalibrationError, match="built-in"):
        add_field(work, "default", BD, field)
    with pytest.raises(CalibrationError, match="item field"):
        add_field(work, SET, BD, TemplateField(key="name", label="名称"))
    with pytest.raises(CalibrationError, match="no template of"):
        add_field(work, SET, DocType.TEST_UAT, field)


def test_a_choice_field_needs_its_choices() -> None:
    with pytest.raises(ValueError, match="choices"):
        TemplateField(key="priority", label="優先度", value_type="choice")
    with pytest.raises(ValueError, match="choices"):
        TemplateField(key="priority", label="優先度", choices=["高"])


def test_a_clone_binds_a_field_in_a_free_column_and_keeps_it_until_unbound(
    with_fields: Path,
) -> None:
    path = bind_field(with_fields, SET, BD, "基本設計一覧", "G", "owner_team")
    template = load_template(path)
    (table,) = template.bindings.tables
    assert {c.col: c.field for c in table.columns}["G"] == "template:owner_team"
    with pytest.raises(CalibrationError, match="still printed"):
        remove_field(with_fields, SET, BD, "owner_team")
    with pytest.raises(CalibrationError, match="no item table"):
        bind_field(with_fields, SET, BD, "表紙", "G", "owner_team")
    with pytest.raises(CalibrationError, match="row number"):
        bind_field(with_fields, SET, BD, "t1", "A", "owner_team")
    with pytest.raises(CalibrationError, match="no template field"):
        bind_field(with_fields, SET, BD, "t1", "H", "ghost")
    remove_field(with_fields, SET, BD, "release_on")
    assert [f.key for f in load_template(path).definition.template_fields] == [
        "owner_team",
        "priority",
    ]
    with pytest.raises(CalibrationError, match="no template field"):
        remove_field(with_fields, SET, BD, "release_on")


def test_a_calibrated_set_binds_through_its_draft_and_a_rebuild_keeps_the_fields(
    work: Path,
) -> None:
    company = "sample-sier"
    add_field(work, company, BD, TemplateField(key="owner_team", label="担当チーム"))
    bind_field(work, company, BD, "基本設計一覧", "G", "owner_team")
    draft = calibration.load_draft(work, company, BD)
    assert {c.col: c.field for c in draft.tables[0].columns}["G"] == "template:owner_team"
    assert calibration.check(work, company, BD) == []
    calibration.set_column(work, company, BD, "基本設計一覧", "G", None)  # rebuilt from the draft
    definition = load_template(calibration.paths_for(work, company, BD).definition).definition
    assert [f.key for f in definition.template_fields] == ["owner_team"]
    with pytest.raises(CalibrationError, match="not a field"):
        calibration.set_column(work, company, BD, "基本設計一覧", "G", "template:ghost")


def test_an_unknown_template_column_fails_to_load(work: Path) -> None:
    path = calibration.paths_for(work, SET, BD).definition
    data = json.loads(path.read_text("utf-8"))
    data["cell_bindings"]["tables"][0]["columns"][-1]["field"] = "template:ghost"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InvalidTemplateError, match="template:ghost"):
        load_template(path)


def _design(store: ProjectStore) -> str:
    return next(d.id for d, _ in latest_documents(store) if d.type is BD)


def _ref(doc_id: str, version: int) -> str:
    return f"json/basic_design/{doc_id}.v{version}.json"


def _with_values(store: ProjectStore, values: dict[str, str]) -> None:
    doc, content = get_document(store, _design(store))
    first, *rest = content.items
    items = [first.model_copy(update={"template_fields": values}), *rest]
    version = doc.version + 1
    add_document(
        store,
        doc.model_copy(update={"version": version, "content_ref": _ref(doc.id, version)}),
        content.model_copy(update={"items": items}),
    )


def test_the_excel_column_prints_the_value(with_fields: Path, chain: ProjectStore) -> None:
    from masterba.rendering.project import render_bytes

    bind_field(with_fields, SET, BD, "t1", "G", "owner_team")
    calibration.confirm(with_fields, SET, BD, "anna")
    assert resolve_template(with_fields / "templates", SET, BD).definition.company_id == SET
    _with_values(chain, {"owner_team": "会計チーム"})
    data = render_bytes(chain, _design(chain), with_fields / "templates")
    path = with_fields / "out.xlsx"
    path.write_bytes(data)
    sheet = load_workbook(path)["基本設計一覧"]
    assert sheet["G10"].value == "会計チーム"
    assert sheet["G11"].value is None


def test_a_new_version_without_values_keeps_the_last_ones(
    with_fields: Path, chain: ProjectStore
) -> None:
    _with_values(chain, {"owner_team": "会計チーム"})
    doc, content = get_document(chain, _design(chain))
    plain = [i.model_copy(update={"template_fields": {}}) for i in content.items]
    version = doc.version + 1
    add_document(
        chain,
        doc.model_copy(update={"version": version, "content_ref": _ref(doc.id, version)}),
        content.model_copy(update={"items": plain}),
    )
    _, stored = get_document(chain, doc.id)
    assert stored.items[0].template_fields == {"owner_team": "会計チーム"}
    assert stored.items[1].template_fields == {}


def test_an_item_without_values_is_stored_and_dumped_as_before(chain: ProjectStore) -> None:
    doc, content = get_document(chain, _design(chain))
    assert "template_fields" not in content.items[0].model_dump(mode="json")
    stored = (chain.path / doc.content_ref).read_text("utf-8")
    assert "template_fields" not in stored


MD = """# {{$document.title}}

<!-- rows items -->
| 名称 | 担当 |
|---|---|
| {{name}} | {{template:owner_team}} |
<!-- /rows -->
"""


def test_a_markdown_template_prints_a_field_the_set_has(
    with_fields: Path, chain: ProjectStore
) -> None:
    from masterba.rendering.markdown import render_markdown

    with pytest.raises(InvalidTemplateError, match="template:owner_team"):
        parse_markdown_template(MD, BD)
    parsed = parse_markdown_template(MD, BD, template_keys=["owner_team"])
    assert "field:template:owner_team" in parsed.data_kinds()
    set_markdown_template(with_fields, SET, BD, MD.encode())
    resolved = resolve_markdown_template(with_fields / "templates", SET, BD)
    assert "field:template:owner_team" in resolved.data_kinds()
    _with_values(chain, {"owner_team": "会計|チーム"})
    text = render_markdown(chain, _design(chain), templates_root=with_fields / "templates")
    assert "会計\\|チーム" in text
    with pytest.raises(CalibrationError, match="still printed"):
        remove_field(with_fields, SET, BD, "owner_team")
