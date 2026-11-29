"""Content a patch drops must be declared (spec 07 section 4.2)."""

from masterba.change import PatchContext, PatchOp, RevisionPatch, apply_patch, validate_patch
from masterba.change.losses import dropped_sentences, sentences
from masterba.change.reviser import patch_view
from masterba.models import BasicDesignContent, BasicDesignItem
from masterba.models.enums import BasicDesignKind, DocType

DOC = "DOC-BASIC_DESIGN-0001"
ITEM = f"{DOC}#item.1"
TEXT = (
    "通常画面操作は3秒以内に応答する。"
    "50名同時利用時は通常操作が全件成功し、95%が3秒以内に応答する。"
    "CSV一括取込は対象外である。"
)
CTX = PatchContext(DOC, DocType.BASIC_DESIGN, "DR-0053", frozenset({"DOC-SRS-0001#item.1"}), 1)


def content() -> BasicDesignContent:
    item = BasicDesignItem(
        item_id=ITEM,
        kind=BasicDesignKind.FUNCTION,
        name="性能",
        description=TEXT,
        realizes=["DOC-SRS-0001#item.1"],
    )
    second = item.model_copy(update={"item_id": f"{DOC}#item.2", "name": "同時実行テスト"})
    return BasicDesignContent(items=[item, second])


def gate(*ops: PatchOp) -> list[str]:
    return validate_patch(content(), RevisionPatch(operations=list(ops), summary="s"), CTX, {})


def update(description: str, drops: list[str] | None = None) -> PatchOp:
    return PatchOp(
        op="update",
        item_id=ITEM,
        fields={"description": description},
        reason="DR-0053",
        drops=drops or [],
    )


def test_sentences_split_japanese_and_english_text() -> None:
    assert sentences("A first one. A second one!\nA third one") == [
        "A first one.",
        "A second one!",
        "A third one",
    ]
    assert sentences(TEXT)[0] == "通常画面操作は3秒以内に応答する。"
    assert sentences(["短い", "一つ目の文です。二つ目の文です。"]) == [
        "一つ目の文です。",
        "二つ目の文です。",
    ]
    assert sentences(3) == []


def test_changing_a_figure_inside_a_sentence_drops_nothing() -> None:
    assert gate(update(TEXT.replace("3秒", "2秒"))) == []
    assert dropped_sentences(TEXT, TEXT + "追加の文です。") == []


def test_an_undeclared_deleted_sentence_is_sent_back() -> None:
    # What the live run did: the concurrency criteria disappeared with the 3秒 sentence.
    errors = gate(update("通常画面操作は2秒以内に応答する。CSV一括取込は対象外である。"))
    assert len(errors) == 1
    assert errors[0].startswith(f"operation 1 (update): {ITEM} description drops text")
    assert "50名同時利用時は通常操作が全件成功し" in errors[0]


def test_a_declared_deletion_passes_and_reaches_qa() -> None:
    dropped = "50名同時利用時は通常操作が全件成功し、95%が3秒以内に応答する。"
    op = update("通常画面操作は2秒以内に応答する。CSV一括取込は対象外である。", [dropped])
    assert gate(op) == []
    patch = RevisionPatch(operations=[op], summary="s")
    view = patch_view(apply_patch(content(), patch, CTX, {}), content(), patch)
    assert f'drops (declared): "{dropped}"' in view


def test_a_remove_must_name_the_item_in_drops() -> None:
    removed = PatchOp(op="remove", item_id=f"{DOC}#item.2", reason="DR-0053")
    [error] = gate(removed)
    assert error.startswith(f"operation 1 (remove): removing {DOC}#item.2 is not declared")
    assert gate(removed.model_copy(update={"drops": [f"{DOC}#item.2"]})) == []


def test_references_and_names_are_not_checked() -> None:
    renamed = PatchOp(op="update", item_id=ITEM, fields={"name": "応答性能"}, reason="r")
    assert gate(renamed) == []
