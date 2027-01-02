"""Spec 68: `masterba lessons ledger` and `lessons report`."""

import json
import shutil
from pathlib import Path

import pytest

from lessonhelpers import code_report, doc_run, message
from masterba.cli import main
from masterba.lessons import LEDGER

REPO = Path(__file__).parents[1]


@pytest.fixture
def root(git_repo: Path) -> Path:
    shutil.copytree(REPO / "templates", git_repo / "templates")
    return git_repo


def test_ledger_and_report(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    doc_run(root, "PRJ-001", "RUN-0001", [message("qa", "writer", "[SRS-07] a")])
    code_report(root, "PRJ-002", "RUN-0001", {"SL-01": ["review: DDD-03"]})
    assert main(["--root", str(root), "lessons", "ledger"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["rows"], out["runs"]) == (2, 2)
    assert (root / LEDGER).is_file()
    assert main(["--root", str(root), "lessons", "report", "--source", "review"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [k["key"] for k in report["by_key"]] == ["review: DDD-03"]


def test_report_builds_the_ledger_and_exits_3_with_no_run(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(root), "lessons", "report"]) == 3
    assert json.loads(capsys.readouterr().out)["rows"] == 0
    assert (root / LEDGER).is_file()
    doc_run(root, "PRJ-001", "RUN-0001", [message("qa", "writer", "[SRS-07] a")])
    assert main(["--root", str(root), "lessons", "report"]) == 3  # the old ledger is read
    capsys.readouterr()
    assert main(["--root", str(root), "lessons", "report", "--rebuild"]) == 0
