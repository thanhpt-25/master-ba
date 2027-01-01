import json
from pathlib import Path

import pytest

from benchhelpers import CASE, write_case
from masterba.bench import CaseError, find_case, list_cases, load_case
from masterba.bench.cases import STAGES
from masterba.models.enums import DocLanguage, ReviewStage

BENCHMARKS = Path(__file__).parents[2] / "benchmarks"


def test_a_case_gets_the_defaults(cases: Path) -> None:
    case = load_case(cases / CASE)
    assert case.stages == STAGES
    assert case.language is DocLanguage.EN
    config = case.project_config()
    assert config.review_gates is True
    assert config.document_language is DocLanguage.EN
    assert config.project_id == "PRJ-001"
    assert case.intake_path.name == "intake.txt"
    assert len(case.intake_sha256()) == 64


def test_a_case_sets_project_settings(tmp_path: Path) -> None:
    folder = write_case(tmp_path, config={"team_max_rounds": 5, "team_token_budget": None})
    config = load_case(folder).project_config()
    assert config.team_max_rounds == 5
    assert config.team_token_budget is None


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"stages": ["srs"]}, "in order from brd"),
        ({"stages": ["brd", "basic"]}, "in order from brd"),
        ({"stages": []}, "at least one stage"),
        ({"config": {"team_max_rounds": 0}}, "team_max_rounds"),
        ({"config": {"review_gates": False}}, "may not set review_gates"),
        ({"config": {"unknown_field": 1}}, "unknown_field"),
        ({"intake": "missing.txt"}, "not a file of the case"),
        ({"intake": "../intake.txt"}, "not a file of the case"),
        ({"id": "Other"}, "lower-case"),
        ({"id": "other"}, "not the folder's name"),
    ],
)
def test_a_bad_case_is_refused(tmp_path: Path, fields: dict[str, object], message: str) -> None:
    folder = write_case(tmp_path, **fields)
    if fields.get("intake") == "../intake.txt":
        (tmp_path / "intake.txt").write_text("x", "utf-8")
    with pytest.raises(CaseError, match=message):
        load_case(folder)


def test_a_folder_without_a_case(tmp_path: Path) -> None:
    with pytest.raises(CaseError, match="no case.json"):
        load_case(tmp_path)
    (tmp_path / "case.json").write_text("[1]", "utf-8")
    with pytest.raises(CaseError, match="JSON object"):
        load_case(tmp_path)
    (tmp_path / "case.json").write_text("{", "utf-8")
    with pytest.raises(CaseError):
        load_case(tmp_path)


def test_cases_are_listed_and_found(cases: Path) -> None:
    write_case(cases, "second", stages=["brd", "srs"])
    assert [c.id for c in list_cases(cases)] == [CASE, "second"]
    assert find_case(cases, "second").stages == (ReviewStage.BRD, ReviewStage.SRS)
    with pytest.raises(CaseError, match=f"cases: {CASE}, second"):
        find_case(cases, "third")
    with pytest.raises(CaseError, match="not a folder"):
        list_cases(cases / "nothing")


def test_the_committed_cases_load() -> None:
    found = {c.id: c for c in list_cases(BENCHMARKS / "cases")}
    assert set(found) == {"timesheet-ja", "hrm-employee-ja", "expense-en", "large-ja"}
    assert found["expense-en"].language is DocLanguage.EN
    fixtures = Path(__file__).parents[1] / "fixtures" / "intake"
    assert (
        found["timesheet-ja"].intake_path.read_bytes()
        == (fixtures / "timesheet_ja.md").read_bytes()
    )
    assert (
        found["hrm-employee-ja"].intake_path.read_bytes()
        == (fixtures / "hrm_employee_ja.txt").read_bytes()
    )
    thresholds = json.loads((BENCHMARKS / "thresholds.json").read_text("utf-8"))
    assert thresholds["min_score"] == 3 and thresholds["avg_score"] == 3.5
