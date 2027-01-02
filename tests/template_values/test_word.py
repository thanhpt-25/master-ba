"""Spec 60: a set's Word template, checked, filled and issued with the workbook and Markdown."""

import io
import json
import re
import zipfile
from pathlib import Path

import docx
import pytest

from calibration_samples import placeholder_docx_sample
from fieldhelpers import SET
from masterba.calibration.placeholders import analyze_template
from masterba.cli import main
from masterba.library.fields import add_field
from masterba.library.word import remove_word_template, set_word_template, tag_from_report
from masterba.llm import FakeLLM
from masterba.models import BasicDesignContent, TemplateField
from masterba.models.enums import DocType
from masterba.rendering.docx_template import (
    MAX_DOCX_BYTES,
    docx_document,
    parse_docx_template,
    resolve_docx,
)
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.history import build_context
from masterba.rendering.project import docx_path, render_to_project
from masterba.trace_store import ProjectStore, get_document, latest_documents

BD = DocType.BASIC_DESIGN


def tagged_docx(*, extra: str | None = None) -> bytes:
    """A customer-like Word template with every kind of tag of spec 60."""
    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "文書番号 {{$document.id}}"
    document.add_heading("{{$document.title}}", level=1)
    document.add_paragraph("版数: {{$document.version_label}}")
    document.add_heading("結合テスト観点", level=2)
    document.add_paragraph("{{section it_viewpoints}}")
    table = document.add_table(rows=2, cols=3)
    for cell, text in zip(table.rows[0].cells, ("画面ID", "画面名", "担当チーム"), strict=True):
        cell.text = text
    row = ('{{#items where="kind=screen"}}{{$code}}', "{{name}}", "{{template:owner_team}}")
    for cell, text in zip(table.rows[1].cells, row, strict=True):
        cell.text = text
    document.add_paragraph("{{#items}}")
    document.add_paragraph("■ {{name}}")
    document.add_paragraph("{{description}}")
    document.add_paragraph("{{/items}}")
    history = document.add_table(rows=2, cols=2)
    history.rows[0].cells[0].text = "版"
    history.rows[0].cells[1].text = "日付"
    history.rows[1].cells[0].text = "{{#revisions}}{{version_label}}"
    history.rows[1].cells[1].text = "{{date}}"
    if extra is not None:
        document.add_paragraph(extra)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _texts(data: bytes) -> list[str]:
    document = docx.Document(io.BytesIO(data))
    lines = [p.text for p in document.paragraphs]
    for table in document.tables:
        lines += [" | ".join(c.text for c in row.cells) for row in table.rows]
    lines += [p.text for p in document.sections[0].header.paragraphs]
    return lines


def test_a_template_is_read_with_what_it_prints() -> None:
    template = parse_docx_template(tagged_docx(), BD, template_keys=["owner_team"])
    assert "header:$document.id" in template.kinds
    assert "section:it_viewpoints" in template.kinds
    assert "field:template:owner_team" in template.kinds
    assert "list:$revisions" in template.kinds


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ("{{ghost}}", "unknown tag {{ghost}} outside"),
        ("前文 {{section it_viewpoints}}", "must stand alone"),
        ("{{section background}}", "unknown section background"),
        ("{{#items}}", "not closed"),
        ("{{/items}}", "without an open block"),
        ("{{#steps}}", "unknown repeat source steps"),
        ('{{#revisions where="kind=screen"}}', "is not field=value of an item"),
        ("{{$document.id|nope}}", "unknown value map"),
    ],
)
def test_a_wrong_tag_is_refused_with_its_place(extra: str, problem: str) -> None:
    data = tagged_docx(extra=extra)
    with pytest.raises(InvalidTemplateError, match=re.escape(problem)):
        parse_docx_template(data, BD, template_keys=["owner_team"])


def test_an_unknown_template_field_is_refused() -> None:
    with pytest.raises(InvalidTemplateError, match="template:owner_team"):
        parse_docx_template(tagged_docx(), BD)


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "name", "problem"),
    [
        (b"x", "t.docm", "must be a .docx"),
        (b"not a zip", "t.docx", "not a Word document"),
        (b"0" * (MAX_DOCX_BYTES + 1), "t.docx", "larger than"),
        (_zip({"word/vbaProject.bin": b"x"}), "t.docx", "macros"),
        (_zip({"a.txt": b"x"}), "t.docx", "cannot be read"),
    ],
)
def test_hostile_files_are_refused_before_parsing(data: bytes, name: str, problem: str) -> None:
    with pytest.raises(InvalidTemplateError, match=problem):
        parse_docx_template(data, BD, name)


def _design(store: ProjectStore) -> str:
    return next(d.id for d, _ in latest_documents(store) if d.type is BD)


def test_the_document_fills_the_template_the_same_way_every_time(chain: ProjectStore) -> None:
    doc, content = get_document(chain, _design(chain))
    first = content.items[0]
    items = [first.model_copy(update={"template_fields": {"owner_team": "会計"}}),
             *content.items[1:]]  # fmt: skip
    content = content.model_copy(update={"items": items})
    assert isinstance(content, BasicDesignContent)
    template = parse_docx_template(tagged_docx(), BD, template_keys=["owner_team"])
    context = build_context(chain, doc, content)
    data = docx_document(doc, content, context, template)
    assert data == docx_document(doc, content, context, template)
    lines = _texts(data)
    assert not any("{{" in line for line in lines)
    assert f"文書番号 {doc.id}" in lines
    assert "基本設計書" in lines
    screens = [i for i in content.items if i.kind.value == "screen"]
    rows = [line for line in lines if any(s.name in line for s in screens) and " | " in line]
    assert len(rows) == len(screens)
    assert [line for line in lines if line.startswith("■ ")] == [
        f"■ {i.name}" for i in content.items
    ]
    assert any(line.startswith("1.0") or "|" in line for line in lines)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert {i.date_time for i in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}


def test_a_set_issues_its_word_document_with_the_workbook(
    work: Path, chain: ProjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    from masterba.trace_store import get_config, set_config

    add_field(work, SET, BD, TemplateField(key="owner_team", label="担当チーム"))
    set_config(chain, get_config(chain).model_copy(update={"company_id": SET}))
    with pytest.raises(InvalidTemplateError):
        set_word_template(work, SET, BD, tagged_docx(extra="{{ghost}}"))
    assert resolve_docx(work / "templates", SET, BD) is None
    set_word_template(work, SET, BD, tagged_docx())
    assert resolve_docx(work / "templates", "default", BD) is None
    doc_id = _design(chain)
    render_to_project(chain, doc_id, work / "templates")
    doc, _ = get_document(chain, doc_id)
    assert docx_path(chain, doc).is_file()

    def cli(*args: str) -> int:
        return main(["--root", str(work), *args], llm_factory=lambda model: FakeLLM([]))

    out = work / "out.docx"
    assert cli("export", "document", "--project", "PRJ-001", "--doc", doc_id,
               "--format", "docx", "--out", str(out)) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["format"] == "docx"
    assert any(doc_id in line for line in _texts(out.read_bytes()))
    target = ("--company", SET, "--type", "BASIC_DESIGN")
    assert cli("template", "word", "show", *target) == 0
    assert "field:template:owner_team" in json.loads(capsys.readouterr().out)["prints"]
    preview = work / "preview.docx"
    assert cli("template", "word", "preview", *target, "--out", str(preview)) == 0
    capsys.readouterr()
    assert not any("{{" in line for line in _texts(preview.read_bytes()))
    inside = work / "templates" / "x.docx"
    assert cli("template", "word", "preview", *target, "--out", str(inside)) == 1
    assert remove_word_template(work, SET, BD)
    assert not remove_word_template(work, SET, BD)
    assert cli("template", "word", "show", *target) == 1
    assert cli("export", "document", "--project", "PRJ-001", "--doc", doc_id,
               "--format", "docx", "--out", str(out)) == 1  # fmt: skip


def test_the_placeholder_report_becomes_tags_in_the_customers_document(
    tmp_path: Path, work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = placeholder_docx_sample(tmp_path / "bd.docx")
    report = analyze_template(sample, BD)
    tagged = tag_from_report(sample, report)
    lines = _texts(tagged.data)
    assert "文書番号 | {{$document.id}}" in lines
    assert any(line.startswith("{{#items}}{{item_id}} | {{name}} | {{template:") for line in lines)
    assert any("承認印" in line for line in lines)  # a stamp is left for a person
    assert any(entry["reason"].startswith("manual") for entry in tagged.skipped)
    report_path = tmp_path / "bd.placeholders.json"
    report_path.write_text(report.model_dump_json(), encoding="utf-8")
    out = tmp_path / "tagged.docx"
    args = ["--root", str(work), "template", "word", "tag", str(sample), str(report_path)]
    assert main([*args, "--out", str(out)], llm_factory=lambda m: FakeLLM([])) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["tagged"] and out.is_file()
    xlsx_report = report.model_copy(update={"format": "xlsx"})
    with pytest.raises(Exception, match="not of a Word template"):
        tag_from_report(sample, xlsx_report)
