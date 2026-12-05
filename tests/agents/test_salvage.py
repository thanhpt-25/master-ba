"""Spec 36: repair of a malformed designer draft and of its optional parts."""

from typing import Any

from factories import login_design_draft, login_srs_draft
from masterba.agents import BasicDesignDraft
from masterba.agents.design_writer import active_srs_items, tidy_design_draft, write_design
from masterba.agents.detail_writer import DetailDesignDraft, DraftDetailItem, write_detail
from masterba.agents.diagrams import DraftDiagram
from masterba.agents.sections import DraftSection
from masterba.llm import FakeLLM, LLMOutputError
from masterba.models import BasicDesignItem, SrsItem
from masterba.models.enums import (
    BasicDesignKind,
    DetailDesignKind,
    DiagramKind,
    DocLanguage,
    SectionKey,
)
from masterba.pipeline import assign_srs_ids


def _raw() -> dict[str, Any]:
    return login_design_draft().model_dump(mode="json")


def test_a_clean_draft_parses_to_the_same_value() -> None:
    draft = login_design_draft()
    assert BasicDesignDraft.model_validate(draft.model_dump(mode="json")) == draft


def test_a_section_written_as_an_item_is_moved_to_sections() -> None:
    raw = _raw()
    raw["items"].append(
        {"kind": "section", "key": "background", "body": "Why.", "sources": ["DOC-SRS-0001#item.1"]}
    )
    draft = BasicDesignDraft.model_validate(raw)
    assert len(draft.items) == len(login_design_draft().items)
    assert [s.key for s in draft.sections] == [SectionKey.BACKGROUND]


def test_a_section_shaped_item_without_a_body_is_dropped() -> None:
    raw = _raw()
    raw["items"].append({"kind": "section", "key": "background"})
    assert BasicDesignDraft.model_validate(raw) == login_design_draft()


def test_item_level_answers_are_lifted_and_unknown_keys_removed() -> None:
    raw = _raw()
    raw["items"][0]["answers"] = [
        {"ref": "DOC-BASIC_DESIGN-0001#item.1", "text": "ok"},
        {"text": "no ref"},
    ]
    raw["items"][0]["errors"] = ["x"]
    draft = BasicDesignDraft.model_validate(raw)
    assert [(a.ref, a.text) for a in draft.answers] == [("DOC-BASIC_DESIGN-0001#item.1", "ok")]
    assert draft.items == login_design_draft().items


def test_the_detail_draft_is_salvaged_the_same_way() -> None:
    raw = {
        "items": [
            {
                "kind": "section",
                "key": "constraints",
                "body": "b",
                "sources": ["DOC-BASIC_DESIGN-0001#item.1"],
            }
        ]
    }
    # No real item is left, so the draft is still invalid, but the section was moved first.
    try:
        DetailDesignDraft.model_validate(raw)
    except ValueError as exc:
        assert "items" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a draft without items must be rejected")


def test_invalid_sections_and_diagrams_are_dropped_with_a_note_each() -> None:
    draft = login_design_draft().model_copy(
        update={
            "sections": [
                DraftSection(key=SectionKey.BACKGROUND, body="ok", sources=["a"]),
                DraftSection(key=SectionKey.CONSTRAINTS, body="bad", sources=["b"]),
            ],
            "diagrams": [
                DraftDiagram(
                    kind=DiagramKind.ER,
                    title="Bad ER",
                    source="nope",
                    refs=["DOC-BASIC_DESIGN-0001#item.1"],
                )
            ],
        }
    )
    tidied, notes = tidy_design_draft(
        draft,
        lambda ss: ["bad source"] if ss[0].key is SectionKey.CONSTRAINTS else [],
        lambda dd: ["must start with erDiagram"],
    )
    assert [s.key for s in tidied.sections] == [SectionKey.BACKGROUND]
    assert tidied.diagrams == []
    assert notes == [
        "section constraints dropped: bad source",
        "diagram 'Bad ER' dropped: must start with erDiagram",
    ]


def test_a_draft_with_nothing_to_drop_is_returned_unchanged() -> None:
    draft = login_design_draft()
    assert tidy_design_draft(draft, lambda ss: [], lambda dd: []) == (draft, [])


def _srs_items() -> list[SrsItem]:
    return active_srs_items(assign_srs_ids(login_srs_draft(), project_id="PRJ-001").content)


def test_a_failing_supplement_keeps_the_first_draft_and_its_tokens() -> None:
    first = BasicDesignDraft(items=login_design_draft().items[:3])
    llm = FakeLLM([first, LLMOutputError("bad", input_tokens=10, output_tokens=5)])
    result = write_design(llm, _srs_items(), DocLanguage.EN, None, [], "DOC-BASIC_DESIGN-0001")
    assert result.value == first
    assert (result.input_tokens, result.output_tokens) == (110, 55)
    assert len(llm.calls) == 2


def test_a_supplement_adds_only_its_items_and_sums_the_tokens() -> None:
    full = login_design_draft()
    extra = BasicDesignDraft(items=full.items[3:], answers=[])
    llm = FakeLLM([BasicDesignDraft(items=full.items[:3]), extra])
    result = write_design(llm, _srs_items(), DocLanguage.EN, None, [], "DOC-BASIC_DESIGN-0001")
    assert result.value.items == full.items
    assert (result.input_tokens, result.output_tokens) == (200, 100)
    assert "design items that realise them" in llm.calls[1].user


def test_the_detail_writer_supplements_unrefined_basic_items() -> None:
    basic = [
        BasicDesignItem(
            item_id="DOC-BASIC_DESIGN-0001#item.1",
            kind=BasicDesignKind.FUNCTION,
            name="A",
            description="a",
            realizes=["DOC-SRS-0001#item.1"],
        ),
        BasicDesignItem(
            item_id="DOC-BASIC_DESIGN-0001#item.2",
            kind=BasicDesignKind.FUNCTION,
            name="B",
            description="b",
            realizes=["DOC-SRS-0001#item.1"],
        ),
    ]

    def detail(ref: str) -> DetailDesignDraft:
        return DetailDesignDraft(
            items=[DraftDetailItem(kind=DetailDesignKind.MODULE, name=ref, spec="s", refines=[ref])]
        )

    llm = FakeLLM([detail(basic[0].item_id), detail(basic[1].item_id)])
    result = write_detail(llm, basic, DocLanguage.EN, None, [], "DOC-DETAIL_DESIGN-0001")
    assert [i.refines for i in result.value.items] == [[b.item_id] for b in basic]
    assert "DOC-BASIC_DESIGN-0001#item.2" in llm.calls[1].user
