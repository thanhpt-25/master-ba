"""Spec 67: fix notes of earlier slices, keyed without a model call."""

from masterba.impl.agents import CodeIssue
from masterba.impl.carry import (
    HEADING,
    KEY_CHARS,
    TEXT_CHARS,
    CarryNote,
    carried_keys,
    carry_lines,
    gate_key,
    gate_notes,
    keep_last,
    review_key,
    review_notes,
)


def issue(check: str = "DDD-03", path: str | None = "src/a.ts") -> CodeIssue:
    return CodeIssue(
        checklist_id=check,
        severity="blocking",
        path=path,
        message="reaches the ORM",
        action_required="go through the repository interface",
    )


def test_a_gate_key_drops_the_path_and_the_values() -> None:
    one = gate_key("backend/src/a.ts: no @trace header in the first 5 lines (name the items)")
    two = gate_key("frontend/src/b.tsx: no @trace header in the first 5 lines (name the items)")
    assert one == two
    assert one is not None and one.startswith("gate: no @trace header")
    assert "backend" not in one and "5" not in one


def test_a_gate_key_drops_a_line_number_and_quoted_values() -> None:
    one = gate_key("src/x.ts:12: import 'pg' leaves the workspace")
    two = gate_key("src/y.ts:40: import 'typeorm' leaves the workspace")
    assert one == two == "gate: import <value> leaves the workspace"


def test_a_gate_key_is_cut() -> None:
    key = gate_key("src/x.ts: " + "word " * 100)
    assert key is not None and len(key) <= KEY_CHARS and key.endswith("...")


def test_a_failed_coverage_run_is_not_noted() -> None:
    assert gate_key("the coverage run failed: docker went away") is None
    notes = gate_notes("SL-01", ["the coverage run failed: x", "src/a.ts: a raw <table>"])
    assert notes == [CarryNote("SL-01", "gate: a raw <table>", "src/a.ts: a raw <table>")]


def test_a_review_key_is_the_checklist_id() -> None:
    assert review_key(issue()) == "review: DDD-03"
    [note] = review_notes("SL-02", [issue()])
    assert note.key == "review: DDD-03"
    assert note.text == (
        "[DDD-03] src/a.ts: reaches the ORM Fix: go through the repository interface"
    )


def test_a_long_text_is_cut() -> None:
    [note] = gate_notes("SL-01", ["src/a.ts: " + "x" * 1000])
    assert len(note.text) <= TEXT_CHARS


def test_a_slice_keeps_one_note_per_key_the_last() -> None:
    pending: dict[str, CarryNote] = {}
    keep_last(pending, [CarryNote("SL-01", "k", "first"), CarryNote("SL-01", "j", "other")])
    keep_last(pending, [CarryNote("SL-01", "k", "second")])
    assert [(n.key, n.text) for n in pending.values()] == [("j", "other"), ("k", "second")]


NOTES = [
    CarryNote("SL-01", "gate: a", "a in 1"),
    CarryNote("SL-01", "review: DDD-03", "ddd in 1"),
    CarryNote("SL-02", "gate: b", "b in 2"),
    CarryNote("SL-03", "review: DDD-03", "ddd in 3"),
]


def test_lines_put_keys_of_more_slices_first_then_the_last_noted() -> None:
    lines = carry_lines(NOTES, "SL-04", 5)
    assert lines[0] == HEADING
    items = [line for line in lines if line.startswith("- ")]
    assert items == ["- (SL-01, SL-03) ddd in 3", "- (SL-02) b in 2", "- (SL-01) a in 1"]


def test_lines_keep_the_limit() -> None:
    assert carried_keys(NOTES, "SL-04", 2) == ["review: DDD-03", "gate: b"]
    assert carry_lines(NOTES, "SL-04", 0) == []


def test_a_slice_does_not_see_its_own_notes() -> None:
    assert carried_keys(NOTES, "SL-02", 5) == ["review: DDD-03", "gate: a"]


def test_no_section_without_notes() -> None:
    assert carry_lines([], "SL-01", 5) == []


def test_a_note_goes_to_json_and_back() -> None:
    note = NOTES[1]
    assert CarryNote.from_json(note.to_json()) == note
    assert note.to_json() == {"slice": "SL-01", "key": "review: DDD-03", "text": "ddd in 1"}
