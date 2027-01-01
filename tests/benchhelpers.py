"""Scripted models and cases for the benchmark tests (spec 17)."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from factories import (
    draft_for,
    intake_path,
    login_design_draft,
    login_detail_draft,
    login_srs_draft,
    login_test_draft,
    login_unit_draft,
    qa_pass,
)
from masterba.llm import LLM, LLMResult
from masterba.llm.base import T
from masterba.llm.probe import PROBE_TOOL

CASE = "login-en"


@dataclass
class ByTool:
    """A scripted model that answers by tool name, so one instance serves every role."""

    answers: dict[str, list[BaseModel | Exception]]
    asked: list[str] = field(default_factory=list)
    cached: int = 20

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        if tool_name == PROBE_TOOL:
            return LLMResult(output.model_validate({"ready": True}), 0, 0)
        self.asked.append(tool_name)
        queue = self.answers.get(tool_name)
        if not queue:
            raise AssertionError(f"no scripted answer for {tool_name}")
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert isinstance(answer, output)
        return LLMResult(answer, 100, 50, self.cached)


def chain_answers(
    runs: int = 1, *, brd_first: Sequence[BaseModel | Exception] = ()
) -> dict[str, list[BaseModel | Exception]]:
    """What the four stages of the login case ask, `runs` times over."""
    return {
        "submit_brd": [*brd_first, *[draft_for("login_system.txt") for _ in range(runs)]],
        "submit_srs": [login_srs_draft() for _ in range(runs)],
        "submit_basic_design": [login_design_draft() for _ in range(runs)],
        "submit_tests": [login_test_draft() for _ in range(runs)],
        "submit_detail_design": [login_detail_draft() for _ in range(runs)],
        "submit_unit_tests": [login_unit_draft() for _ in range(runs)],
        "submit_qa_report": [qa_pass() for _ in range(6 * runs)],
    }


def factory_of(model: ByTool) -> Callable[[str], LLM]:
    made: list[str] = []

    def factory(name: str) -> LLM:
        made.append(name)
        return model

    factory.made = made  # type: ignore[attr-defined]
    return factory


def write_case(root: Path, case_id: str = CASE, /, **fields: object) -> Path:
    folder = root / case_id
    folder.mkdir(parents=True)
    (folder / "intake.txt").write_text(intake_path("login_system.txt").read_text("utf-8"), "utf-8")
    data = {"id": case_id, "title": "login", "intake": "intake.txt", "language": "en", **fields}
    (folder / "case.json").write_text(json.dumps(data), "utf-8")
    return folder
