"""Spec 69 sections 2 and 3: propose, approve, reject and retire lessons."""

import datetime as dt
from pathlib import Path

import pytest

from lessonhelpers import doc_run, message
from masterba.lessons.store import (
    MAX_PER_ROLE,
    LessonError,
    approve,
    checks,
    lesson_text,
    listing,
    load_lessons,
    propose,
    save_lessons,
    set_aside,
)

DAY = dt.date(2027, 1, 2)
ENTRIES = {"SRS-02": "Every functional statement is verifiable.", "DDD-03": "No ORM in domain."}


def three_runs(
    root: Path, body: str = "[SRS-02] SRS#item.1: no hint", sender: str = "qa", first: int = 1
) -> None:
    for project, n in (("PRJ-001", first), ("PRJ-001", first + 1), ("PRJ-002", first)):
        doc_run(root, project, f"RUN-{n:04d}", [message(sender, "writer", body)])


def test_a_candidate_becomes_a_pending_lesson_once(tmp_path: Path) -> None:
    three_runs(tmp_path)
    [lesson] = propose(tmp_path, entries=ENTRIES, today=DAY)
    assert (lesson.id, lesson.key, lesson.stage, lesson.role) == (
        "L-0001",
        "qa: SRS-02",
        "SRS",
        "writer",
    )
    assert lesson.text == "Before you answer, check: Every functional statement is verifiable."
    assert lesson.status == "pending" and lesson.created == "2027-01-02"
    assert lesson.evidence.runs == 3 and lesson.evidence.projects == 2
    assert lesson.sources == ["PRJ-001 RUN-0001", "PRJ-001 RUN-0002", "PRJ-002 RUN-0001"]
    assert len(lesson.check_sha) == 64
    assert propose(tmp_path, entries=ENTRIES) == []


def test_below_the_threshold_nothing_is_proposed(tmp_path: Path) -> None:
    doc_run(tmp_path, "PRJ-001", "RUN-0001", [message("qa", "writer", "[SRS-02] a")])
    assert propose(tmp_path, entries=ENTRIES) == []
    assert propose(tmp_path, entries=ENTRIES, min_runs=1, min_projects=1) != []


def test_a_key_whose_checklist_entry_is_gone_is_not_proposed(tmp_path: Path) -> None:
    three_runs(tmp_path, "[SRS-99] gone")
    assert propose(tmp_path, entries=ENTRIES) == []


def test_a_gate_key_gets_its_own_text(tmp_path: Path) -> None:
    three_runs(tmp_path, "item 'x' has no trace", sender="gate")
    [lesson] = propose(tmp_path, entries=ENTRIES)
    assert lesson.text == (
        "Earlier drafts were refused for this; make sure yours is not: item <value> has no trace"
    )
    assert lesson.check_sha == ""


def test_the_texts_come_from_the_real_checklists() -> None:
    entries = checks()
    assert "SRS-02" in entries and "DDD-03" in entries
    found = lesson_text("review: DDD-03", entries)
    assert found is not None and found[0].startswith("Before you answer, check: ")


def test_approve_sets_the_basis_and_may_take_a_new_text(tmp_path: Path) -> None:
    three_runs(tmp_path)
    propose(tmp_path, entries=ENTRIES)
    lesson = approve(tmp_path, "L-0001", text="  Give every statement an acceptance hint. ")
    assert lesson.status == "approved" and lesson.text == "Give every statement an acceptance hint."
    assert lesson.basis == ["PRJ-001 RUN-0001", "PRJ-001 RUN-0002", "PRJ-002 RUN-0001"]
    with pytest.raises(LessonError, match="not pending"):
        approve(tmp_path, "L-0001")
    with pytest.raises(LessonError, match="no lesson"):
        approve(tmp_path, "L-0099")


def test_a_text_with_personal_data_or_two_lines_is_refused(tmp_path: Path) -> None:
    three_runs(tmp_path)
    propose(tmp_path, entries=ENTRIES)
    with pytest.raises(LessonError, match="spec 30"):
        approve(tmp_path, "L-0001", text="Ask taro.yamada@example.co.jp first.")
    with pytest.raises(LessonError, match="one line"):
        approve(tmp_path, "L-0001", text="one\ntwo")
    assert load_lessons(tmp_path)[0].status == "pending"


def test_a_role_takes_at_most_the_limit(tmp_path: Path) -> None:
    three_runs(tmp_path)
    [first] = propose(tmp_path, entries=ENTRIES)
    others = [
        first.model_copy(update={"id": f"L-{n:04d}", "key": f"qa: X-{n}", "status": "approved"})
        for n in range(2, MAX_PER_ROLE + 2)
    ]
    save_lessons(tmp_path, [first, *others])
    with pytest.raises(LessonError, match="retire or merge"):
        approve(tmp_path, "L-0001")


def test_reject_and_retire(tmp_path: Path) -> None:
    three_runs(tmp_path)
    three_runs(tmp_path, "[DDD-03] b", first=5)
    propose(tmp_path, entries=ENTRIES)
    rejected = set_aside(tmp_path, "L-0001", "rejected", "a fault of the SRS gate", today=DAY)
    assert (rejected.status, rejected.note, rejected.decided) == (
        "rejected",
        "a fault of the SRS gate",
        "2027-01-02",
    )
    with pytest.raises(LessonError, match="not approved"):
        set_aside(tmp_path, "L-0002", "retired")
    approve(tmp_path, "L-0002")
    assert set_aside(tmp_path, "L-0002", "retired").status == "retired"
    doc_run(tmp_path, "PRJ-003", "RUN-0001", [message("qa", "writer", "[SRS-02] c")])
    assert propose(tmp_path, entries=ENTRIES) == []  # a decided key is not proposed again
    assert [x["status"] for x in listing(tmp_path)] == ["rejected", "retired"]
    assert [x["id"] for x in listing(tmp_path, "retired")] == ["L-0002"]
