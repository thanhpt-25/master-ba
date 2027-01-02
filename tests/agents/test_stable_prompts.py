"""Spec 71: the writers, testers and the QA reviewer of the document stages mark the part of
their prompt that stays the same over the rounds, so a client that caches reads it again."""

from collections.abc import Callable

import pytest
from pydantic import BaseModel

from factories import (
    draft_for,
    login_design_draft,
    login_detail_draft,
    login_srs_draft,
    login_test_draft,
    login_unit_draft,
    make_basic_item,
    make_brd,
    make_brd_item,
    make_requirement,
    qa_pass,
)
from masterba.agents import (
    brd_requirements,
    design_writer,
    detail_writer,
    load_checklist,
    review,
    write_brd,
    write_design,
    write_detail,
    write_srs,
    write_tests,
    write_unit_tests,
)
from masterba.agents.design_writer import active_srs_items
from masterba.agents.qa_reviewer import checklist_path
from masterba.llm import FakeLLM
from masterba.llm.base import STABLE_END, mark_stable
from masterba.models.enums import DocLanguage
from masterba.pipeline import assign_srs_ids

LANG = DocLanguage.EN
BLOCK = "<reference_block>\nKB-0001#1: passwords expire after 90 days\n</reference_block>"
SRS = active_srs_items(assign_srs_ids(login_srs_draft(), project_id="PRJ-001").content)
BASIC = [make_basic_item("DOC-BASIC_DESIGN-0001", i) for i in (1, 2)]
BRD = brd_requirements(make_brd(make_brd_item("DOC-BRD-0001", 1)), [make_requirement(1)])
FEEDBACK = ["[BRD-01] item.1: name the actor"]


def split(user: str) -> tuple[str, str]:
    head, mark, tail = user.partition(STABLE_END)
    assert mark, "the prompt has no cache line"
    assert STABLE_END not in tail
    return head, tail


def test_mark_stable_keeps_the_head_the_same_with_or_without_the_rest() -> None:
    assert mark_stable("a") == f"a\n\n{STABLE_END}"
    assert mark_stable("a", "b") == f"a\n\n{STABLE_END}\n\nb"
    assert split(mark_stable("a"))[0] == split(mark_stable("a", "b"))[0] == "a\n\n"


Writer = Callable[[FakeLLM, bool], object]

WRITERS: dict[str, tuple[Writer, BaseModel, str]] = {
    "brd": (
        lambda llm, revise: write_brd(
            llm,
            "Users log in.",
            LANG,
            draft_for("login_system.txt") if revise else None,
            FEEDBACK,
            "DOC-BRD-0001",
            references=BLOCK,
        ),
        draft_for("login_system.txt"),
        "<previous_draft>",
    ),
    "srs": (
        lambda llm, revise: write_srs(
            llm,
            BRD,
            LANG,
            login_srs_draft() if revise else None,
            FEEDBACK,
            "DOC-SRS-0001",
            references=BLOCK,
            upstream_sections="<brd_sections>\nbackground\n</brd_sections>",
        ),
        login_srs_draft(),
        "<previous_draft>",
    ),
    "basic": (
        lambda llm, revise: write_design(
            llm,
            SRS,
            LANG,
            login_design_draft() if revise else None,
            FEEDBACK,
            "DOC-BASIC_DESIGN-0001",
            references=BLOCK,
            brd="REQ-0001 log in",
        ),
        login_design_draft(),
        "<previous_design>",
    ),
    "detail": (
        lambda llm, revise: write_detail(
            llm,
            BASIC,
            LANG,
            login_detail_draft() if revise else None,
            FEEDBACK,
            "DOC-DETAIL_DESIGN-0001",
            references=BLOCK,
            srs="SRS item 1",
        ),
        login_detail_draft(),
        "<previous_design>",
    ),
}


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_a_writer_sends_the_same_stable_part_in_every_round(name: str) -> None:
    call, response, previous_tag = WRITERS[name]
    first, second = FakeLLM([response]), FakeLLM([response])
    call(first, False)
    call(second, True)
    head, tail = split(first.calls[0].user)
    again, revision = split(second.calls[0].user)
    assert head == again
    assert BLOCK in head  # the block of the writer is looked up once per stage
    assert tail == ""  # a first draft has nothing after the line
    assert revision.lstrip().startswith(previous_tag)
    assert first.calls[0].system == second.calls[0].system


def test_the_testers_keep_the_upstream_stable_and_the_design_after_the_line() -> None:
    llm = FakeLLM([login_test_draft(), login_test_draft()])
    for previous in (None, login_test_draft()):
        write_tests(
            llm,
            login_design_draft(),
            SRS,
            LANG,
            previous,
            FEEDBACK,
            "DOC-BASIC_DESIGN-0001",
            "DOC-TEST_IT-0001",
            "DOC-TEST_ST-0001",
            references=BLOCK,
        )
    heads = [split(c.user) for c in llm.calls]
    assert heads[0][0] == heads[1][0]
    assert heads[0][0].startswith("<srs>") and "<design>" not in heads[0][0]
    assert heads[0][1].lstrip().startswith("<design>") and BLOCK in heads[0][1]
    assert "<previous_tests>" in heads[1][1]

    unit = FakeLLM([login_unit_draft()])
    write_unit_tests(
        unit,
        login_detail_draft(),
        BASIC,
        LANG,
        None,
        [],
        "DOC-DETAIL_DESIGN-0001",
        "DOC-TEST_UT-0001",
        references=BLOCK,
    )
    head, tail = split(unit.calls[0].user)
    assert head.startswith("<basic_design>") and "<detail_design>" not in head
    assert tail.lstrip().startswith("<detail_design>")


def test_a_supplement_request_reuses_the_cached_system_prompt() -> None:
    wanted = design_writer._supplement_request(SRS, login_design_draft(), [SRS[0].item_id])
    assert wanted.startswith(f"{STABLE_END}\n\n<srs>")
    detail = detail_writer._supplement_request(BASIC, login_detail_draft(), [BASIC[0].item_id])
    assert detail.startswith(f"{STABLE_END}\n\n<basic_design>")


def ask_qa(upstream: str, references: str, changing_upstream: str = "") -> str:
    llm = FakeLLM([qa_pass()])
    review(
        llm,
        checklist=load_checklist(checklist_path("tests")),
        item_counts={},
        upstream=upstream,
        draft_view="the draft",
        language=LANG,
        references=references,
        changing_upstream=changing_upstream,
    )
    return llm.calls[0].user


def test_the_reviewer_keeps_the_upstream_and_the_block_before_the_draft() -> None:
    head, tail = split(ask_qa(upstream="the SRS", references=BLOCK))
    assert head == f"<upstream>\nthe SRS\n</upstream>\n\n{BLOCK}\n\n"
    assert tail.strip() == "<draft>\nthe draft\n</draft>"


def test_the_design_the_tests_are_read_against_is_after_the_line() -> None:
    user = ask_qa(upstream="the SRS", references=BLOCK, changing_upstream="Basic Design:\nD")
    head, tail = split(user)
    assert head == "<upstream>\nthe SRS\n\n"
    assert tail.strip().startswith("Basic Design:\nD\n</upstream>")
    assert tail.index(BLOCK) < tail.index("<draft>")
    # without the line the request reads as the upstream in one piece
    assert user.replace(f"\n\n{STABLE_END}", "").startswith(
        "<upstream>\nthe SRS\n\nBasic Design:\nD\n</upstream>"
    )
