"""Spec 73 sections 2 and 4: designs written in parts, and quotes matched loosely."""

import pytest

from factories import draft_req, intake_path, login_design_draft, login_srs_draft
from masterba.agents import BrdDraft, validate_draft
from masterba.agents.design_writer import active_srs_items, uncovered_srs, write_design
from masterba.agents.requirements_analyst import quote_found
from masterba.llm import FakeLLM, LLMOutputError
from masterba.models.enums import DocLanguage, ReqCategory
from masterba.pipeline import assign_srs_ids

LOGIN_TEXT = intake_path("login_system.txt").read_text(encoding="utf-8")
SRS_ITEMS = active_srs_items(assign_srs_ids(login_srs_draft(), project_id="PRJ-001").content)
DESIGN = login_design_draft()
DOC = "PRJ-001-BD-001"


def quote(text: str, line: int = 4, end: int | None = None) -> list[str]:
    draft = BrdDraft(requirements=[draft_req("A", ReqCategory.FUNCTIONAL, line, text, end=end)])
    return validate_draft(draft, LOGIN_TEXT)


def test_quotes_dashes_width_and_edges_do_not_make_a_quote_wrong() -> None:
    assert quote("“Customers who forget the password must be able to reset it by email.”") == []
    assert quote("Customers who forget the password must be able to reset it by email") == []
    assert quote("Ｃustomers who forget the password") == []  # a full-width letter
    assert quote("   4| Customers who forget the password") == []  # the line number copied


def test_a_quote_cut_with_an_ellipsis_keeps_its_fragments_in_order() -> None:
    assert quote("Customers who forget ... reset it by email") == []
    assert quote("reset it by email ... Customers who forget") != []  # order matters
    assert quote("Customers … by email") != []  # a fragment too short to be evidence


def test_words_of_its_own_are_still_refused() -> None:
    errors = quote("Customers who lose the password can reset it by email")
    assert errors == ["requirement 1: evidence_quote is not found in lines 4-4"]


def test_a_quote_on_other_lines_says_where_it_is() -> None:
    errors = quote("The portal must stay available 24 hours a day", line=4)
    assert errors == [
        "requirement 1: evidence_quote is not found in lines 4-4 (it is in lines 5-5: "
        "cite those lines)"
    ]


def test_japanese_quotes_ignore_spaces_between_characters() -> None:
    assert quote_found("「経費 を 申請 する」", "社員は経費を申請する。")
    assert quote_found("社員は経費を…すぐに申請する。", "社員は経費を月末までにすぐに申請する。")
    assert quote_found("経費を申請する", "社員は経費を申請する。", loose=False)
    assert not quote_found("「経費 を 申請 する」", "社員は経費を申請する。", loose=False)
    assert not quote_found("経費を精算する", "社員は経費を申請する。")


def test_the_exact_match_stays_available() -> None:
    draft = BrdDraft(
        requirements=[
            draft_req("A", ReqCategory.FUNCTIONAL, 4, "“Customers who forget the password”")
        ]
    )
    assert validate_draft(draft, LOGIN_TEXT, loose=False) != []
    assert validate_draft(draft, LOGIN_TEXT) == []


def cut(tokens: int = 100) -> LLMOutputError:
    return LLMOutputError("model ran out of output tokens", 10, tokens, cut=True)


def halves() -> tuple[list[str], object, object]:
    keys = [i.item_id for i in SRS_ITEMS]
    first = DESIGN.model_copy(
        update={"items": [i for i in DESIGN.items if set(i.realizes) & set(keys[:2])]}
    )
    rest = DESIGN.model_copy(
        update={
            "items": [i for i in DESIGN.items if not set(i.realizes) & set(keys[:2])],
            "sections": [],
            "diagrams": [],
        }
    )
    return keys, first, rest


def test_a_design_cut_in_one_answer_is_written_in_two_halves() -> None:
    keys, first, rest = halves()
    llm = FakeLLM([cut(), first, rest])  # type: ignore[list-item]
    result = write_design(llm, SRS_ITEMS, DocLanguage.EN, None, [], DOC)
    assert uncovered_srs(result.value, SRS_ITEMS) == []
    assert len(result.value.items) == len(DESIGN.items)
    assert (result.input_tokens, result.output_tokens) == (210, 200)  # the cut one too
    whole, part1, part2 = llm.calls
    assert keys[3] in whole.user
    assert keys[0] in part1.user and keys[3] not in part1.user
    assert "not yet realised" in part2.user and keys[3] in part2.user


def test_a_part_size_writes_in_parts_from_the_start() -> None:
    _, first, rest = halves()
    llm = FakeLLM([first, rest])  # type: ignore[list-item]
    result = write_design(llm, SRS_ITEMS, DocLanguage.EN, None, [], DOC, part_size=2)
    assert uncovered_srs(result.value, SRS_ITEMS) == []
    assert len(llm.calls) == 2


def test_a_part_cut_again_is_split_down_to_one_item() -> None:
    _, first, rest = halves()
    llm = FakeLLM([cut(), first, cut(), rest, rest])  # type: ignore[list-item]
    result = write_design(llm, SRS_ITEMS, DocLanguage.EN, None, [], DOC)
    assert uncovered_srs(result.value, SRS_ITEMS) == []
    assert len(llm.calls) == 5


def test_a_single_item_cut_is_an_output_error_with_every_token() -> None:
    one = SRS_ITEMS[:1]
    llm = FakeLLM([cut(7)])
    with pytest.raises(LLMOutputError) as error:
        write_design(llm, one, DocLanguage.EN, None, [], DOC)
    assert error.value.output_tokens == 7

    llm = FakeLLM([cut(7), cut(8), cut(9)])
    with pytest.raises(LLMOutputError) as error:
        write_design(llm, SRS_ITEMS[:2], DocLanguage.EN, None, [], DOC)
    assert error.value.cut
    assert error.value.output_tokens == 7 + 8  # the whole and the first half, both cut


def test_an_answer_that_was_not_cut_is_not_split() -> None:
    llm = FakeLLM([LLMOutputError("does not fit", 1, 1)])
    with pytest.raises(LLMOutputError, match="does not fit"):
        write_design(llm, SRS_ITEMS, DocLanguage.EN, None, [], DOC)
    assert len(llm.calls) == 1
