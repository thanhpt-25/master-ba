"""The report of an implementation run, results in the test specs, Excel and RTM (spec 44 s. 9)."""

import io
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from implhelpers import IT_IDS, ST_IDS, green, run, system_green, ut
from masterba.cli import main
from masterba.impl.report import get_report, rtm_columns
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.models import TestSpecContent
from masterba.models.enums import TeamRunStatus, TestResult
from masterba.pipeline import run_impl
from masterba.rendering.code_report import TITLE, code_report_bytes, code_report_filename
from masterba.trace_store import ProjectStore, get_code_index, get_document, rtm
from pipeline.test_impl_pipeline import NEST, happy_models

UNIT = SandboxStep.TEST_UNIT
SERVICE = "backend/src/access/application/slice1.service.ts"
COVERAGE = {SERVICE: 100.0, "backend/src/order-history/application/slice3.service.ts": 80.0}


def sandbox_with_coverage() -> FakeSandbox:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    last = green(1, 2, 3)
    last[-1] = SandboxResult(step=SandboxStep.COVERAGE, exit_code=0, coverage=COVERAGE)
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *last, *system_green())
    return sandbox


@pytest.fixture
def done(chain: ProjectStore) -> ProjectStore:
    result = run_impl(chain, happy_models().picker(), sandbox_with_coverage(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.report == f"code/reports/{result.run_id}.json"
    assert result.results_written == (
        "DOC-TEST_UT-0001 v2",
        "DOC-TEST_IT-0001 v2",
        "DOC-TEST_ST-0001 v2",
    )
    return chain


def test_a_done_run_writes_its_report(done: ProjectStore) -> None:
    report = get_report(done)
    assert report.profile == "nestjs-react" and report.options["frontend"] == "react"
    assert report.totals["UT"]["passed"] == 5 and report.totals["UT"]["failed"] == 0
    assert report.totals["IT"].pop("passed") == 5 and not any(report.totals["IT"].values())
    assert report.totals["ST"]["passed"] == len(ST_IDS)
    by_id = {c.test_id: c for c in report.cases}
    service = next(u for u in get_code_index(done).units if u.path == SERVICE)
    first = by_id["TC-UT-0001"]
    assert first.slice_id == "SL-01" and first.result == "passed"
    assert first.test_files == ["backend/test/unit/access/slice1.spec.ts"]
    assert service.id in first.code_units
    assert by_id["TC-ST-0001"].test_files == ["e2e/tests/system.e2e.ts"]
    assert report.coverage_layers == {"application": 90.0}
    assert report.coverage_contexts == {"access": 100.0, "order_history": 80.0}
    assert report.coverage_min == 80
    assert [s.id for s in report.slices] == ["SL-01", "SL-02", "SL-03"]
    assert report.slices[0].green_attempts == 1
    assert set(report.tokens_by_role) == {
        "file-scout",
        "design-reader",
        "architect",
        "test-writer",
        "coder",
        "reviewer",
        "e2e-writer",
    }
    assert sum(report.tokens_by_role.values()) == sum(report.tokens_by_model.values())
    row = next(r for r in report.rtm if r.test_id == "TC-UT-0001")
    assert row.requirements and all(r.startswith("REQ-") for r in row.requirements)
    assert "DOC-DETAIL_DESIGN-0001#item.1" in row.design_refs
    assert service.id in row.code_units and row.result == "passed"
    assert {r.test_id for r in report.rtm} == {c.test_id for c in report.cases}
    assert json.loads((done.path / "code/reports" / f"{report.run_id}.json").read_text())


def test_the_results_go_into_new_versions_of_the_test_specs(done: ProjectStore) -> None:
    report = get_report(done)
    for doc_id, ids in (("DOC-TEST_IT-0001", IT_IDS), ("DOC-TEST_ST-0001", ST_IDS)):
        doc, content = get_document(done, doc_id)
        assert doc.version == 2
        before, _ = get_document(done, doc_id, 1)
        assert doc.status is before.status
        assert isinstance(content, TestSpecContent)
        cases = {c.test_id: c for c in content.items}
        assert all(cases[tc].last_result is TestResult.PASSED for tc in ids)
        assert all(cases[tc].run_id == report.run_id for tc in ids)


def test_the_rtm_gains_code_and_result_columns(done: ProjectStore) -> None:
    paths = rtm(done, "REQ-0001")
    code, results = rtm_columns(done, paths)
    assert results and set(results.values()) == {"passed"}
    assert any(code.values())
    assert set(code) == set(results)


def test_the_excel_report_is_deterministic_and_in_japanese(done: ProjectStore) -> None:
    data = code_report_bytes(done)
    assert data == code_report_bytes(done)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == [
        "概要",
        "テスト結果",
        "カバレッジ",
        "スライス",
        "トレーサビリティ",
        "トークン",
        "AI呼び出し",
    ]
    summary = wb["概要"]
    assert summary["A1"].value == TITLE
    values = [c.value for row in summary.iter_rows() for c in row if c.value is not None]
    assert "単体テスト" in values and "システムテスト" in values and "アプリケーション層" in values
    cases = wb["テスト結果"]
    assert cases["B5"].value == "TC-IT-0001" and cases["D5"].value == "合格"
    assert code_report_filename(done).startswith(f"{done.project_id}_{TITLE}_RUN-")


def test_there_is_no_report_before_a_run(chain: ProjectStore) -> None:
    with pytest.raises(FileNotFoundError, match="no implementation report yet"):
        get_report(chain)
    with pytest.raises(FileNotFoundError, match="RUN-0099"):
        get_report(chain, "RUN-0099")


def test_the_cli_exports_the_report(
    done: ProjectStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "report.xlsx"
    root = done.root.parent
    capsys.readouterr()
    args = ["--root", str(root), "export", "code-report", "--project", done.project_id]
    assert main([*args, "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == {"register": "code-report", "path": str(out)}
    assert load_workbook(out).sheetnames[0] == "概要"
    assert main([*args, "--run", "RUN-0099"]) != 0
