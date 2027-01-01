from pathlib import Path

import pytest

from calibration_samples import brd_sample, placeholder_xlsx_sample
from masterba.calibration import CalibrationError
from masterba.calibration.placeholders import PlaceholderKind, Signal, analyze_template
from masterba.models.enums import DocType


def test_an_excel_template_yields_the_expected_candidates(tmp_path: Path) -> None:
    sample = placeholder_xlsx_sample(tmp_path / "basic.xlsx")

    report = analyze_template(sample, DocType.BASIC_DESIGN)

    found = [(c.location, c.label, c.signals) for c in report.candidates]
    assert found == [
        ("画面一覧!F3", "遷移条件", [Signal.UNMAPPED_COLUMN]),
        ("画面一覧!G3", "備考", [Signal.UNMAPPED_COLUMN]),
        ("表紙!B5", "承認印", [Signal.EMPTY_VALUE_CELL]),
        ("表紙!B6", "顧客担当者", [Signal.EMPTY_VALUE_CELL]),
        ("表紙!B7", "納品先", [Signal.MARKER_TEXT]),
        ("表紙!B9", "レビュー日", [Signal.FILL_COLOR]),
        ("表紙!A11", "delivery_note", [Signal.EXPLICIT_TAG]),
    ]
    assert report.candidates[0].sample == "成功時"
    assert report.classified_by == "code" and report.tokens.input == 0


def test_the_code_classes_of_the_excel_template(tmp_path: Path) -> None:
    report = analyze_template(placeholder_xlsx_sample(tmp_path / "b.xlsx"), DocType.BASIC_DESIGN)

    classes = [(c.kind, c.proposed_key, c.value_type) for c in report.classes]
    new = PlaceholderKind.NEW_CONTENT
    assert classes == [
        (new, "new_1", "text"),
        (new, "new_2", "text"),
        (PlaceholderKind.MANUAL, None, None),
        (new, "new_3", "text"),
        (new, "new_4", "text"),
        (new, "new_5", "date"),
        (new, "delivery_note", "text"),
    ]
    assert report.new_content == 6 and report.counts[PlaceholderKind.MANUAL] == 1


def test_a_template_that_calibration_maps_fully_asks_for_nothing_new(tmp_path: Path) -> None:
    report = analyze_template(brd_sample(tmp_path / "brd.xlsx"), DocType.BRD)

    assert [c.label for c in report.candidates] == ["備考"]
    assert report.new_content == 1


@pytest.mark.parametrize("name", ["t.xlsm", "t.xls", "t.csv"])
def test_other_files_are_refused_before_parsing(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_bytes(b"not a workbook")

    with pytest.raises(CalibrationError):
        analyze_template(path, DocType.BRD)


def test_a_file_that_is_not_a_workbook_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "fake.xlsx"
    path.write_bytes(b"plain text")

    with pytest.raises(CalibrationError, match="not an Excel workbook"):
        analyze_template(path, DocType.BRD)
