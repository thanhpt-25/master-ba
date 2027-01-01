from pathlib import Path

import pytest

from calibration_samples import placeholder_docx_sample
from masterba.calibration import CalibrationError
from masterba.calibration.placeholders import PlaceholderKind, Signal, analyze_template
from masterba.calibration.placeholders import docx as word
from masterba.models.enums import DocType

K = PlaceholderKind


def test_a_word_template_yields_the_expected_candidates(tmp_path: Path) -> None:
    report = analyze_template(placeholder_docx_sample(tmp_path / "b.docx"), DocType.BASIC_DESIGN)

    found = [(c.location, c.label, c.signals) for c in report.candidates]
    assert found == [
        ("t1.r1.c2", "文書番号", [Signal.EMPTY_VALUE_CELL]),
        ("t1.r2.c2", "作成者", [Signal.EMPTY_VALUE_CELL]),
        ("t1.r3.c2", "承認印", [Signal.EMPTY_VALUE_CELL]),
        ("p3", "1. 結合テスト観点", [Signal.INSTRUCTION_PARAGRAPH]),
        ("p5", "2. 運用上の注意", [Signal.INSTRUCTION_PARAGRAPH]),
        ("t2.r1.c1", "項目ID", [Signal.EMPTY_TABLE]),
        ("t2.r1.c2", "画面名", [Signal.EMPTY_TABLE]),
        ("t2.r1.c3", "遷移条件", [Signal.EMPTY_TABLE]),
        ("p8", "3. 画面一覧", [Signal.HIGHLIGHTED_RUN]),
        ("p9", "delivery_date", [Signal.EXPLICIT_TAG]),
        ("sdt1", "顧客名", [Signal.CONTENT_CONTROL]),
    ]
    assert report.candidates[4].context == "2. 運用上の注意"
    assert report.candidates[10].sample == "顧客名を入力"
    assert report.format == "docx"


def test_the_code_classes_of_the_word_template(tmp_path: Path) -> None:
    report = analyze_template(placeholder_docx_sample(tmp_path / "b.docx"), DocType.BASIC_DESIGN)

    classes = [(c.kind, c.field or c.source or c.proposed_key) for c in report.classes]
    assert classes == [
        (K.DOCUMENT_INFO, "$document.id"),
        (K.DOCUMENT_INFO, "$document.author"),
        (K.MANUAL, None),
        (K.EXISTING_FIELD, "section:it_viewpoints"),
        (K.NEW_CONTENT, "new_1"),
        (K.EXISTING_FIELD, "item_id"),
        (K.EXISTING_FIELD, "name"),
        (K.NEW_CONTENT, "new_2"),
        (K.FIXED_TEXT, None),
        (K.NEW_CONTENT, "delivery_date"),
        (K.DOCUMENT_INFO, "$project.company"),
    ]
    assert report.classes[9].value_type == "date"
    assert report.new_content == 3


def test_a_tag_split_over_runs_is_a_warning(tmp_path: Path) -> None:
    report = analyze_template(placeholder_docx_sample(tmp_path / "b.docx"), DocType.BASIC_DESIGN)

    assert report.warnings == [
        "p9: the tag {{delivery_date}} is split over several runs of the paragraph"
    ]


@pytest.mark.parametrize("name", ["t.docm", "t.doc"])
def test_macro_and_old_word_files_are_refused(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_bytes(b"PK\x03\x04")

    with pytest.raises(CalibrationError, match="must be a .docx"):
        analyze_template(path, DocType.BASIC_DESIGN)


def test_oversized_missing_and_broken_documents_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(CalibrationError, match="does not exist"):
        analyze_template(tmp_path / "none.docx", DocType.BRD)
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"plain text")
    with pytest.raises(CalibrationError, match="not a Word document"):
        analyze_template(broken, DocType.BRD)
    sample = placeholder_docx_sample(tmp_path / "big.docx")
    monkeypatch.setattr(word, "MAX_BYTES", 10)
    with pytest.raises(CalibrationError, match="larger than"):
        analyze_template(sample, DocType.BRD)


def test_a_zip_that_is_not_a_document_cannot_be_read(tmp_path: Path) -> None:
    import zipfile

    path = tmp_path / "zip.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("hello.txt", "hi")

    with pytest.raises(CalibrationError, match="cannot be read"):
        analyze_template(path, DocType.BRD)


def test_markers_and_tags_in_tables_and_coloured_text(tmp_path: Path) -> None:
    import docx
    from docx.shared import RGBColor

    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "件名"
    table.rows[0].cells[1].text = "〇〇の件"
    table.rows[1].cells[0].text = "{{title}}"
    table.rows[1].cells[1].text = "{% if x %} {{document.id}}"
    paragraph = document.add_paragraph()
    paragraph.add_run("注意書きの例").font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
    path = tmp_path / "t.docx"
    document.save(str(path))

    report = analyze_template(path, DocType.BRD)

    found = {(c.location, c.label): c.signals for c in report.candidates}
    assert found[("t1.r1.c2", "件名")] == [Signal.MARKER_TEXT]
    assert found[("t1.r2.c1", "title")] == [Signal.EXPLICIT_TAG]
    assert ("t1.r2.c2", "if x") in found and ("t1.r2.c2:document.id", "document.id") in found
    assert found[("p1", "")] == [Signal.HIGHLIGHTED_RUN]
    kinds = {c.candidate: c.kind for c in report.classes}
    ids = {(c.location, c.label): c.id for c in report.candidates}
    assert kinds[ids[("t1.r2.c1", "title")]] is K.EXISTING_FIELD
    assert kinds[ids[("t1.r2.c2:document.id", "document.id")]] is K.DOCUMENT_INFO
    assert kinds[ids[("p1", "")]] is K.NEW_CONTENT
