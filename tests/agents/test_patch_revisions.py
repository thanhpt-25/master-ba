"""Spec 38: revisions as patches."""

import pytest

from factories import (
    design_item,
    design_ref,
    detail_ref,
    login_design_draft,
    login_detail_draft,
    login_srs_draft,
    login_test_draft,
    login_unit_draft,
    srs_ref,
    tcase,
)
from masterba.agents.design_writer import (
    BasicDesignPatch,
    DesignItemReplacement,
    active_srs_items,
    apply_basic_patch,
    write_design,
)
from masterba.agents.detail_writer import DetailDesignPatch, apply_detail_patch
from masterba.agents.patch import PatchError, apply_items
from masterba.agents.test_writer import CaseReplacement, TestPatch, apply_test_patch, write_tests
from masterba.agents.unit_test_writer import UnitTestPatch, apply_unit_patch
from masterba.llm import FakeLLM, LLMOutputError
from masterba.models.enums import BasicDesignKind, DocLanguage
from masterba.pipeline import assign_srs_ids

BD, DD = "DOC-BASIC_DESIGN-0001", "DOC-DETAIL_DESIGN-0001"
IT, ST, UT = "DOC-TEST_IT-0001", "DOC-TEST_ST-0001", "DOC-TEST_UT-0001"
SRS_ITEMS = active_srs_items(assign_srs_ids(login_srs_draft(), project_id="PRJ-001").content)


def test_items_are_replaced_removed_and_added_in_that_order() -> None:
    assert apply_items(["a", "b", "c"], "D", [("D#item.2", "B")], ["D#item.1"], ["d"]) == [
        "B",
        "c",
        "d",
    ]


@pytest.mark.parametrize(
    ("replace", "remove", "reason"),
    [
        ([("D#item.4", "x")], [], "D#item.4 is not an item of the previous draft"),
        ([("E#item.1", "x")], [], "E#item.1 is not an item of D"),
        ([("D#item.1", "x"), ("D#item.1", "y")], [], "D#item.1 is named twice in the patch"),
        ([("D#item.1", "x")], ["D#item.1"], "D#item.1 is named twice in the patch"),
    ],
)
def test_a_patch_that_names_an_unknown_or_repeated_item_is_refused(
    replace: list[tuple[str, str]], remove: list[str], reason: str
) -> None:
    with pytest.raises(PatchError, match=reason):
        apply_items(["a", "b", "c"], "D", replace, remove, [])


def test_a_design_patch_keeps_unchanged_items_and_lists() -> None:
    before = login_design_draft()
    new = design_item(BasicDesignKind.SCREEN, "Login screen v2", "Form.", 1)
    after = apply_basic_patch(
        before, BasicDesignPatch(replace=[DesignItemReplacement(ref=design_ref(1), item=new)]), BD
    )
    assert after.items[0] == new
    assert after.items[1:] == before.items[1:]
    assert (after.answers, after.sections, after.diagrams) == (
        before.answers,
        before.sections,
        before.diagrams,
    )


def test_a_patch_that_removes_every_item_is_refused() -> None:
    before = login_detail_draft()
    remove = [detail_ref(n) for n in range(1, len(before.items) + 1)]
    with pytest.raises(PatchError, match="removes every item"):
        apply_detail_patch(before, DetailDesignPatch(remove=remove), DD)


def test_test_refs_are_routed_to_it_or_st_by_document() -> None:
    before = login_test_draft()
    changed = tcase(srs_ref(2))
    patch = TestPatch(
        replace=[CaseReplacement(ref=f"{ST}#item.1", case=changed)],
        remove=[f"{IT}#item.5"],
        add_st=[tcase(srs_ref(3))],
    )
    after = apply_test_patch(before, patch, IT, ST)
    assert after.it_cases == before.it_cases[:4]
    assert after.st_cases == [changed, *before.st_cases[1:], tcase(srs_ref(3))]


def test_a_unit_patch_adds_cases_and_keeps_exclusions() -> None:
    before = login_unit_draft()
    after = apply_unit_patch(before, UnitTestPatch(add_ut=[tcase(detail_ref(1))]), UT)
    assert after.ut_cases == [*before.ut_cases, tcase(detail_ref(1))]
    assert after.exclusions == before.exclusions


def test_a_revision_in_patch_mode_asks_for_a_patch_and_merges_it() -> None:
    before = login_design_draft()
    new = design_item(BasicDesignKind.SCREEN, "Login screen v2", "Form.", 1)
    llm = FakeLLM([BasicDesignPatch(replace=[DesignItemReplacement(ref=design_ref(1), item=new)])])
    result = write_design(llm, SRS_ITEMS, DocLanguage.EN, before, ["fix item 1"], BD, patch=True)
    assert result.value.items == [new, *before.items[1:]]
    assert llm.calls[0].tool_name == "submit_basic_design_patch"
    assert "Return a patch, not the whole document" in llm.calls[0].user


def test_an_unappliable_patch_is_an_unusable_answer_with_its_tokens() -> None:
    llm = FakeLLM([TestPatch(remove=[f"{IT}#item.9"])])
    with pytest.raises(LLMOutputError, match="the patch could not be applied") as caught:
        write_tests(
            llm,
            login_design_draft(),
            SRS_ITEMS,
            DocLanguage.EN,
            login_test_draft(),
            ["x"],
            BD,
            IT,
            ST,
            patch=True,
        )
    assert (caught.value.input_tokens, caught.value.output_tokens) == (100, 50)


def test_full_mode_keeps_the_complete_rewrite_request() -> None:
    llm = FakeLLM([login_design_draft()])
    write_design(llm, SRS_ITEMS, DocLanguage.EN, login_design_draft(), ["x"], BD)
    assert "Return a corrected, complete design." in llm.calls[0].user
    assert llm.calls[0].tool_name == "submit_basic_design"
