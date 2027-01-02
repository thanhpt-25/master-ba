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


def test_propose_list_approve_reject_retire(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for project, run in (("PRJ-001", "RUN-0001"), ("PRJ-001", "RUN-0002"), ("PRJ-002", "RUN-0001")):
        doc_run(root, project, run, [message("qa", "writer", "[SRS-02] a"),
                                     message("qa", "designer", "[BD-01] b")])  # fmt: skip

    def cli(*args: str) -> dict[str, object]:
        assert main(["--root", str(root), "lessons", *args]) == 0
        data: dict[str, object] = json.loads(capsys.readouterr().out)
        return data

    proposed = cli("propose")["proposed"]
    assert isinstance(proposed, list) and [x["key"] for x in proposed] == [
        "qa: BD-01",
        "qa: SRS-02",
    ]
    assert cli("approve", "L-0002", "--text", "Give every statement a hint.")["lesson"]
    assert cli("reject", "L-0001", "--note", "a fault of the gate")["lesson"]
    listed = cli("list", "--status", "approved")["lessons"]
    assert isinstance(listed, list) and len(listed) == 1
    assert listed[0]["after_runs"] == 0 and listed[0]["hint"] == ""
    assert cli("retire", "L-0002")["lesson"]
    assert main(["--root", str(root), "lessons", "approve", "L-0002"]) == 1
    assert "not pending" in capsys.readouterr().err


def test_propose_from_a_batch_and_hold_out_needs_a_batch(
    root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from lessons.test_lessons_batch import write_batch

    batch = write_batch(tmp_path / "A", {"case-a": 2, "case-b": 1})
    assert main(["--root", str(root), "lessons", "propose", "--batch", str(batch)]) == 0
    proposed = json.loads(capsys.readouterr().out)["proposed"]
    assert {x["key"] for x in proposed} == {"qa: SRS-02", "gate: item <value> has no trace"}
    assert main(["--root", str(root), "lessons", "propose", "--hold-out", "case-a"]) == 1
    assert "needs --batch" in capsys.readouterr().err
