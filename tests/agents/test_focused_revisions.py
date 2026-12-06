"""Spec 43: revision requests show what the revision is about."""

from factories import (
    design_ref,
    detail_ref,
    login_design_draft,
    login_detail_draft,
    login_srs_draft,
    login_test_draft,
    login_unit_draft,
)
from masterba.agents.design_writer import (
    BasicDesignPatch,
    active_srs_items,
    write_design,
)
from masterba.agents.detail_writer import DetailDesignPatch, active_basic_items, write_detail
from masterba.agents.focus import (
    NOTE,
    changed_refs,
    focus_view,
    maybe_focus,
    refs_in,
    worth_focusing,
)
from masterba.agents.test_writer import TestPatch, write_tests
from masterba.agents.unit_test_writer import UnitTestPatch, write_unit_tests
from masterba.llm import FakeLLM
from masterba.models import BasicDesignContent, BasicDesignItem
from masterba.models.enums import DocLanguage
from masterba.pipeline import assign_basic_ids, assign_srs_ids
from masterba.pipeline.stage import LastSeen
from masterba.team import DesignTestResult

BD, DD = "DOC-BASIC_DESIGN-0001", "DOC-DETAIL_DESIGN-0001"
IT, ST, UT = "DOC-TEST_IT-0001", "DOC-TEST_ST-0001", "DOC-TEST_UT-0001"
SRS_ITEMS = active_srs_items(assign_srs_ids(login_srs_draft(), project_id="PRJ-001").content)


def _basic_items() -> list[BasicDesignItem]:
    artifacts = assign_basic_ids(
        DesignTestResult(login_design_draft(), login_test_draft()), project_id="PRJ-001"
    )
    content = artifacts.documents[0][1]
    assert isinstance(content, BasicDesignContent)
    return active_basic_items(content)


BASIC_ITEMS = _basic_items()

VIEW = "\n".join(
    [
        "D#item.1 [screen] One: first",
        "  facet of one",
        "D#item.2 [screen] Two: second",
        "  facet of two",
        "D#item.3 [screen] Three: third",
        "D#item.4 [screen] Four: fourth",
        "Answers the designer gave to the tester:",
        "- D#item.2: an answer",
        "Document sections:",
        "- [purpose] " + "x" * 300,
        "Diagrams:",
        "- [sequence] Login (draws D#item.1):",
        "    sequenceDiagram",
        "    A->>B: hi",
    ]
)


def test_focus_view_keeps_named_items_and_shortens_the_rest() -> None:
    shown = focus_view(VIEW, {"D#item.2"}).split("\n")
    assert shown[0] == NOTE
    assert "D#item.2 [screen] Two: second" in shown
    assert "  facet of two" in shown
    assert "  facet of one" not in shown
    assert "D#item.1 (unchanged) [screen] One: first" in shown
    assert "- D#item.2: an answer" in shown
    assert max(len(line) for line in shown if line.startswith("- [purpose]")) == 120
    assert "- [sequence] Login (draws D#item.1):" in shown
    assert "    sequenceDiagram" not in shown


def test_focus_is_only_used_for_at_most_half_of_the_items() -> None:
    assert worth_focusing({"a", "b"}, 4)
    assert not worth_focusing({"a", "b", "c"}, 4)
    assert not worth_focusing(set(), 4)
    assert maybe_focus(VIEW, set()) == VIEW
    assert maybe_focus(VIEW, {"D#item.1", "D#item.2", "D#item.3"}) == VIEW


def test_refs_in_finds_the_document_refs_only() -> None:
    lines = ["fix D#item.3, and D#item.12.", "see E#item.1", "none"]
    assert refs_in(lines, "D") == {"D#item.3", "D#item.12"}


def test_changed_refs_compares_item_blocks() -> None:
    after = VIEW.replace("  facet of two", "  facet of two, revised")
    assert changed_refs(VIEW, after) == {"D#item.2"}


def test_a_designer_patch_shows_only_the_named_items_in_full() -> None:
    llm = FakeLLM([BasicDesignPatch()])
    before = login_design_draft()
    write_design(
        llm, SRS_ITEMS, DocLanguage.EN, before, [f"{design_ref(2)}: too vague"], BD, patch=True
    )
    user = llm.calls[0].user
    assert NOTE in user
    assert f"{design_ref(1)} (unchanged)" in user
    assert f"{design_ref(2)} (unchanged)" not in user


def test_a_designer_patch_without_item_refs_or_in_full_mode_sees_everything() -> None:
    before = login_design_draft()
    llm = FakeLLM([BasicDesignPatch(), before])
    write_design(llm, SRS_ITEMS, DocLanguage.EN, before, ["general issue"], BD, patch=True)
    write_design(llm, SRS_ITEMS, DocLanguage.EN, before, [f"{design_ref(2)}: x"], BD)
    assert all(NOTE not in call.user for call in llm.calls)


def test_a_detail_designer_patch_is_focused_too() -> None:
    llm = FakeLLM([DetailDesignPatch()])
    write_detail(
        llm,
        BASIC_ITEMS,
        DocLanguage.EN,
        login_detail_draft(),
        [f"{detail_ref(3)}: wrong"],
        DD,
        patch=True,
    )
    assert f"{detail_ref(1)} (unchanged)" in llm.calls[0].user


def test_a_tester_patch_follows_the_design_change() -> None:
    before = login_design_draft()
    changed = before.items[2].model_copy(update={"description": "Changed behaviour."})
    after = before.model_copy(update={"items": [*before.items[:2], changed, *before.items[3:]]})
    llm = FakeLLM([TestPatch()])
    write_tests(
        llm,
        after,
        SRS_ITEMS,
        DocLanguage.EN,
        login_test_draft(),
        [f"{ST}#item.1: expected result is vague"],
        BD,
        IT,
        ST,
        patch=True,
        design_before=before,
    )
    user = llm.calls[0].user
    design_part = user.split("<design>")[1].split("</design>")[0]
    assert f"{design_ref(3)} [" in design_part
    assert f"{design_ref(1)} (unchanged)" in design_part
    tests_part = user.split("<previous_tests>")[1]
    assert f"{IT}#item.3 [IT]" in tests_part  # verifies the changed item
    assert f"{ST}#item.1 [ST]" in tests_part  # named in the feedback
    assert f"{IT}#item.1 (unchanged)" in tests_part


def test_a_tester_patch_without_a_remembered_design_sees_everything() -> None:
    llm = FakeLLM([TestPatch()])
    design = login_design_draft()
    write_tests(
        llm,
        design,
        SRS_ITEMS,
        DocLanguage.EN,
        login_test_draft(),
        [f"{IT}#item.1: x"],
        BD,
        IT,
        ST,
        patch=True,
    )
    assert NOTE not in llm.calls[0].user


def test_a_unit_tester_patch_follows_the_detail_change() -> None:
    before = login_detail_draft()
    changed = before.items[0].model_copy(update={"spec": "Changed spec."})
    after = before.model_copy(update={"items": [changed, *before.items[1:]]})
    llm = FakeLLM([UnitTestPatch()])
    write_unit_tests(
        llm,
        after,
        BASIC_ITEMS,
        DocLanguage.EN,
        login_unit_draft(),
        ["re-check"],
        DD,
        UT,
        patch=True,
        design_before=before,
    )
    user = llm.calls[0].user
    assert f"{UT}#item.1 [UT]" in user
    assert f"{UT}#item.2 (unchanged)" in user
    assert f"{detail_ref(2)} (unchanged)" in user


def test_last_seen_hands_over_the_previous_design() -> None:
    seen: LastSeen[str] = LastSeen()
    assert seen.call("a", lambda before: before) is None
    assert seen.call("b", lambda before: before) == "a"
