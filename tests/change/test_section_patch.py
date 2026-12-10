"""A patch can rewrite a document's section text (spec 07 section 4.3)."""

from masterba.change import PatchContext, PatchOp, RevisionPatch, apply_patch, validate_patch
from masterba.change.reviser import document_view, patch_view
from masterba.models import (
    BasicDesignContent,
    BasicDesignItem,
    DocumentSection,
    TestSpecContent,
    payload_sections,
)
from masterba.models.enums import BasicDesignKind, DocType, SectionKey

DOC = "DOC-BASIC_DESIGN-0001"
NAME = f"{DOC}#it_viewpoints"
BODY = "通常画面操作の応答時間を確認する。50名同時利用時は全操作成功であることを確認する。"
CTX = PatchContext(DOC, DocType.BASIC_DESIGN, "DR-0130", frozenset({"DOC-SRS-0001#item.1"}), 1)


def content() -> BasicDesignContent:
    item = BasicDesignItem(
        item_id=f"{DOC}#item.1",
        kind=BasicDesignKind.FUNCTION,
        name="性能",
        description="通常画面操作は2秒以内に応答する。",
        realizes=["DOC-SRS-0001#item.1"],
    )
    section = DocumentSection(key=SectionKey.IT_VIEWPOINTS, body=BODY, sources=["REQ-0019"])
    return BasicDesignContent(items=[item], sections=[section])


def section_op(body: object, key: str = "it_viewpoints", drops: list[str] | None = None) -> PatchOp:
    return PatchOp.model_validate(
        {"op": "section", "section": key, "fields": {"body": body}, "reason": "DR-0130"}
        | {"drops": drops or []}
    )


def test_an_empty_item_id_counts_as_none() -> None:
    raw = {"op": "section", "item_id": "", "section": "it_viewpoints", "reason": "r"}
    assert PatchOp.model_validate(raw).item_id is None


def run(*ops: PatchOp) -> RevisionPatch:
    return RevisionPatch(operations=list(ops), summary="s")


def gate(*ops: PatchOp) -> list[str]:
    return validate_patch(content(), run(*ops), CTX, {})


def test_the_reviser_sees_the_sections_after_the_items() -> None:
    lines = document_view(content()).splitlines()
    assert lines[0].startswith('{"item_id": "DOC-BASIC_DESIGN-0001#item.1"')
    assert lines[1] == f'{{"section": "it_viewpoints", "body": "{BODY}"}}'


def test_a_section_operation_changes_only_the_body() -> None:
    new = BODY.replace("50名", "100名")
    result = apply_patch(content(), run(section_op(new)), CTX, {})
    [section] = payload_sections(result.content)
    assert section.body == new
    assert section.sources == ["REQ-0019"]
    assert result.content.items == content().items
    assert gate(section_op(new)) == []
    # The original content is not mutated.
    assert content().sections[0].body == BODY


def test_qa_sees_a_labelled_section_line() -> None:
    patch = run(section_op(BODY.replace("50名", "100名")))
    lines = patch_view(apply_patch(content(), patch, CTX, {}), content(), patch).splitlines()
    assert lines[1].startswith(f"{NAME} SECTION (DR-0130): body: [before, no longer")
    assert "100名" in lines[1]
    assert lines[2] == "Unchanged items: 1"


def test_a_dropped_sentence_in_a_section_must_be_declared() -> None:
    shorter = "通常画面操作の応答時間を確認する。"
    [error] = gate(section_op(shorter))
    assert error.startswith(f"operation 1 (section): {NAME} body drops text")
    dropped = "50名同時利用時は全操作成功であることを確認する。"
    assert gate(section_op(shorter, drops=[dropped])) == []


def test_bad_section_operations_are_refused() -> None:
    assert "is not a section of" in gate(section_op("x" * 10, key="background"))[0]
    assert "only a non-empty body" in gate(section_op("  "))[0]
    extra = PatchOp(
        op="section",
        section=SectionKey.IT_VIEWPOINTS,
        fields={"body": BODY, "sources": []},
        reason="r",
    )
    assert "only a non-empty body" in gate(extra)[0]
    twice = gate(section_op(BODY + "追記。"), section_op(BODY + "追記。"))
    assert any("changed twice" in e for e in twice)


def test_test_documents_have_no_sections() -> None:
    ctx = PatchContext("DOC-TEST_IT-0001", DocType.TEST_IT, "DR-0130", frozenset(), 1)
    errors = validate_patch(TestSpecContent(items=[]), run(section_op(BODY)), ctx, {})
    assert "is not a section of DOC-TEST_IT-0001" in errors[0]
