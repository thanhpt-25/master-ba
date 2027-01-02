"""Spec 70: a batch records its first-round keys and lessons, and the comparison reads them."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from benchhelpers import CASE, ByTool, chain_answers, factory_of
from factories import draft_for, qa_block
from masterba.bench import Models, find_case, run_batch
from masterba.bench.lessons_compare import lessons_markdown, side, split_counts, verdict
from masterba.bench.record import RunRecord, StageRecord
from masterba.lessons.prompt import HEADING
from masterba.lessons.store import Lesson, save_lessons
from masterba.llm import LLMResult
from masterba.llm.base import T


@dataclass
class Seen(ByTool):
    systems: dict[str, list[str]] = field(default_factory=dict)

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        self.systems.setdefault(tool_name, []).append(system)
        return super().generate(system=system, user=user, output=output, tool_name=tool_name)


def blocked_once() -> Seen:
    answers = chain_answers()
    answers["submit_brd"].insert(0, draft_for("login_system.txt"))
    answers["submit_qa_report"].insert(0, qa_block("BRD-01"))
    return Seen(answers)


def lessons_file(tmp_path: Path) -> Path:
    lesson = Lesson(
        id="L-0001",
        key="qa: BRD-01",
        source="qa",
        stage="BRD",
        role="writer",
        text="Check BRD-01 before you answer.",
        status="approved",
        created="2027-01-02",
    )
    save_lessons(tmp_path / "source", [lesson])
    return tmp_path / "source" / "lessons" / "lessons.json"


def test_a_run_records_its_first_round_keys_and_no_lessons(cases: Path, tmp_path: Path) -> None:
    model = blocked_once()
    [record] = run_batch([find_case(cases, CASE)], factory_of(model), Models("m1"), tmp_path / "b")
    assert record.result == "done"
    assert record.stages[0].first_round == {"writer": ["qa: BRD-01"]}
    assert record.stages[1].first_round == {}
    assert record.lessons == []
    assert all(HEADING not in s for s in model.systems["submit_brd"])
    assert json.loads((tmp_path / "b" / "batch.json").read_text("utf-8"))["lessons_sha256"] is None


def test_lessons_reach_the_prompts_of_a_batch(cases: Path, tmp_path: Path) -> None:
    model = blocked_once()
    source = lessons_file(tmp_path)
    [record] = run_batch(
        [find_case(cases, CASE)], factory_of(model), Models("m1"), tmp_path / "b", lessons=source
    )
    assert record.lessons == ["BRD writer qa: BRD-01"]
    assert all("- Check BRD-01 before you answer." in s for s in model.systems["submit_brd"])
    assert all(HEADING not in s for s in model.systems["submit_srs"])
    assert all(HEADING not in s for s in model.systems["submit_qa_report"])
    batch = json.loads((tmp_path / "b" / "batch.json").read_text("utf-8"))
    assert len(batch["lessons_sha256"]) == 64


def record(case: str, run: int, brd: list[str], lessons: tuple[str, ...] = ()) -> RunRecord:
    return RunRecord(
        case=case,
        run=run,
        intake_sha256="x",
        models={},
        started="2027-01-02T00:00:00+00:00",
        seconds=1.0,
        result="done",
        stages=[StageRecord(stage="brd", status="done", first_round={"writer": brd})],
        lessons=list(lessons),
    )


LESSON = ("BRD writer qa: BRD-01",)
BEFORE = {
    "a": [record("a", 1, ["qa: BRD-01", "qa: BRD-02"]), record("a", 2, ["qa: BRD-01"])],
    "b": [record("b", 1, ["qa: BRD-01", "qa: BRD-03"])],
}
AFTER = {
    "a": [record("a", 1, ["qa: BRD-02"], LESSON), record("a", 2, [], LESSON)],
    "b": [record("b", 1, ["qa: BRD-01", "qa: BRD-03"], LESSON)],
}
KEYS = {("BRD", "writer", "qa: BRD-01")}


def test_keys_with_a_lesson_are_counted_apart_from_the_control() -> None:
    assert split_counts(BEFORE["a"][0], KEYS) == (1, 1)
    before = side([r for x in BEFORE.values() for r in x], KEYS)
    after = side([r for x in AFTER.values() for r in x], KEYS)
    assert (before.with_lesson, before.control) == (1.0, 0.67)
    assert (after.with_lesson, after.control) == (0.33, 0.67)


def test_the_verdict() -> None:
    before = side([r for x in BEFORE.values() for r in x], KEYS)
    after = side([r for x in AFTER.values() for r in x], KEYS)
    same = (100.0, 100.0), (4.0, 4.0)
    assert verdict(before, after, tokens=same[0], score=same[1], lesson_drop=0.3) == "lessons help"
    assert verdict(before, after, tokens=(100.0, 120.0), score=same[1], lesson_drop=0.3) == (
        "not shown"
    )
    assert verdict(before, after, tokens=same[0], score=(4.0, 3.5), lesson_drop=0.3) == (
        "not shown"
    )
    assert verdict(before, after, tokens=same[0], score=same[1], lesson_drop=0.8) == "not shown"


def test_the_section_per_case_and_none_without_lessons() -> None:
    text = lessons_markdown(BEFORE, AFTER, tokens=(1.0, 1.0), score=(None, None), lesson_drop=0.3)
    assert text.startswith("## Lessons")
    assert "| all | with a lesson | 1 | 0.33 | 67% |" in text
    assert "| a | with a lesson | 1 | 0 | 100% |" in text
    assert "| b | with a lesson | 1 | 1 | 0% |" in text
    assert "Verdict: **lessons help**" in text
    plain = {c: [r.model_copy(update={"lessons": []}) for r in x] for c, x in AFTER.items()}
    assert (
        lessons_markdown(BEFORE, plain, tokens=(1.0, 1.0), score=(None, None), lesson_drop=0.3)
        == ""
    )
