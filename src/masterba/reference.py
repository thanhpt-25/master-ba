"""The reference project (spec 47 section 7.2): a small finished design to prove the harness on.

`reference/<name>/` holds the customer's text and the answers of the document agents. The four
document stages run with those answers, so the gates, links, versions and workbooks are real and
no model is called.
"""

import tomllib
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from masterba.agents.design_writer import BasicDesignDraft
from masterba.agents.detail_writer import DetailDesignDraft
from masterba.agents.qa_reviewer import QaReport
from masterba.agents.requirements_analyst import BrdDraft
from masterba.agents.srs_writer import SrsDraft
from masterba.agents.test_writer import TestDraft
from masterba.agents.unit_test_writer import UnitTestDraft
from masterba.llm import FakeLLM
from masterba.models import ProjectConfig
from masterba.models.enums import DocLanguage, TeamRunStatus
from masterba.pipeline import run_basic_design, run_brd, run_detail_design, run_srs
from masterba.pipeline.stage import StageResult
from masterba.trace_store import ProjectStore, create_project

REFERENCE = Path(__file__).resolve().parents[2] / "reference"
DEFAULT = "equipment-loan"
_T = TypeVar("_T", bound=BaseModel)


def _draft(source: Path, name: str, model: type[_T]) -> _T:
    with (source / f"{name}.toml").open("rb") as file:
        return model.model_validate(tomllib.load(file))


def _done(stage: str, result: StageResult) -> None:
    if result.status is not TeamRunStatus.DONE:
        raise ValueError(f"the {stage} of the reference project stopped: {result.escalations}")


def create_reference_project(root: Path, project_id: str, name: str = DEFAULT) -> ProjectStore:
    """Create the project in the work tree `root` with its approved documents."""
    source = REFERENCE / name
    templates = root / "templates"
    if not (templates / "default").is_dir():  # before the project exists
        raise ValueError(f"no templates in {root}; run `masterba --root {root} doctor --init`")
    brd, srs, basic, basic_tests, detail, unit_tests = (
        FakeLLM([_draft(source, stem, model)])
        for stem, model in (
            ("brd", BrdDraft),
            ("srs", SrsDraft),
            ("basic", BasicDesignDraft),
            ("basic_tests", TestDraft),
            ("detail", DetailDesignDraft),
            ("unit_tests", UnitTestDraft),
        )
    )

    def qa() -> FakeLLM:
        return FakeLLM([QaReport(issues=[]), QaReport(issues=[])])

    config = ProjectConfig(
        project_id=project_id,
        company_id="default",
        document_language=DocLanguage.JA,
        review_gates=False,
    )
    store = create_project(root / "projects", config)
    _done("BRD", run_brd(store, templates, brd, source / "intake.md", qa_llm=qa()))
    _done("SRS", run_srs(store, templates, srs, qa_llm=qa()))
    _done(
        "Basic Design",
        run_basic_design(store, templates, basic, tester_llm=basic_tests, qa_llm=qa()),
    )
    _done(
        "Detail Design",
        run_detail_design(store, templates, detail, tester_llm=unit_tests, qa_llm=qa()),
    )
    return store


__all__ = ["DEFAULT", "REFERENCE", "create_reference_project"]
