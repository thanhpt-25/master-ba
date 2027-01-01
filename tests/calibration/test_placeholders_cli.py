import json
import shutil
import subprocess
from pathlib import Path

import pytest

from calibration_samples import placeholder_docx_sample, placeholder_xlsx_sample
from masterba.calibration.placeholders import Classification, PlaceholderReport
from masterba.cli import main
from masterba.llm import FakeLLM

REPO = Path(__file__).parents[2]


@pytest.fixture
def root(git_repo: Path) -> Path:
    shutil.copytree(
        REPO / "templates", git_repo / "templates", ignore=shutil.ignore_patterns("companies")
    )
    (git_repo / "projects").mkdir(exist_ok=True)
    subprocess.run(["git", "-C", str(git_repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(git_repo), "commit", "-qm", "templates", "--allow-empty"], check=True
    )
    return git_repo


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for folder in ("templates", "projects")
        for p in sorted((root / folder).rglob("*"))
        if p.is_file()
    }


def head(root: Path) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def test_analyze_writes_the_report_and_changes_nothing_in_the_work_tree(
    root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = placeholder_xlsx_sample(tmp_path / "in" / "基本設計.xlsx")
    before, commit = tree(root), head(root)
    out = tmp_path / "report"

    code = main(
        ["--root", str(root), "template", "analyze", str(sample), "--type", "BASIC_DESIGN",
         "--out", str(out)],
        llm_factory=lambda model: FakeLLM([]),
    )  # fmt: skip

    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["new_content"] == 6 and summary["classified_by"] == "code"
    report = PlaceholderReport.model_validate_json(
        (out / "基本設計.placeholders.json").read_text(encoding="utf-8")
    )
    assert report.new_content == 6
    markdown = (out / "基本設計.placeholders.md").read_text(encoding="utf-8")
    assert "# Placeholder report: 基本設計.xlsx" in markdown and "| new_1 | 遷移条件 |" in markdown
    assert tree(root) == before and head(root) == commit


def test_analyze_with_a_model(
    root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from masterba.calibration.placeholders import analyze_template
    from masterba.models.enums import DocType

    sample = placeholder_docx_sample(tmp_path / "b.docx")
    classes = analyze_template(sample, DocType.BASIC_DESIGN).classes
    seen: list[str] = []

    def factory(model: str) -> FakeLLM:
        seen.append(model)
        return FakeLLM([Classification(classes=classes)])

    code = main(
        ["--root", str(root), "template", "analyze", str(sample), "--type", "BASIC_DESIGN",
         "--model", "m1", "--out", str(tmp_path / "r")],
        llm_factory=factory,
    )  # fmt: skip

    assert code == 0 and seen == ["m1"]
    assert json.loads(capsys.readouterr().out)["classified_by"] == "model"


@pytest.mark.parametrize("folder", ["templates", "projects/PRJ-001"])
def test_a_report_folder_inside_the_work_tree_is_refused(
    root: Path, tmp_path: Path, folder: str, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = placeholder_xlsx_sample(tmp_path / "b.xlsx")

    code = main(
        ["--root", str(root), "template", "analyze", str(sample), "--type", "BASIC_DESIGN",
         "--out", str(root / folder)],
        llm_factory=lambda model: FakeLLM([]),
    )  # fmt: skip

    assert code != 0
    assert "may not be written inside" in capsys.readouterr().err
    assert not (root / folder / "b.placeholders.json").exists()


def test_the_report_on_disk_is_redacted(root: Path, tmp_path: Path) -> None:
    from openpyxl import load_workbook

    sample = placeholder_xlsx_sample(tmp_path / "b.xlsx")
    wb = load_workbook(sample)
    wb["表紙"]["B7"] = "〇〇 hanako@example.com"
    wb.save(sample)

    main(
        ["--root", str(root), "template", "analyze", str(sample), "--type", "BASIC_DESIGN",
         "--out", str(tmp_path / "r")],
        llm_factory=lambda model: FakeLLM([]),
    )  # fmt: skip

    report = (tmp_path / "r" / "b.placeholders.json").read_text(encoding="utf-8")
    assert "hanako@example.com" not in report and "⟦EMAIL-1⟧" in report
    assert "hanako@example.com" not in (tmp_path / "r" / "b.placeholders.md").read_text("utf-8")
