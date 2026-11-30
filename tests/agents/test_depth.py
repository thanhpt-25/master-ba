"""Depth gate of the design stages (spec 33 section 2)."""

import pytest

from factories import design_item, detail_item, full_depth
from masterba.agents.depth import DEPTH_BY_KIND, depth_view, steps, validate_depth
from masterba.models.enums import BasicDesignKind, DetailDesignKind, FacetKey
from masterba.models.payloads import FACET_LABELS, ItemFacet, ItemField

KINDS: list[BasicDesignKind | DetailDesignKind] = [*BasicDesignKind, *DetailDesignKind]


def test_every_design_kind_has_a_depth_rule_and_every_facet_a_label() -> None:
    assert set(DEPTH_BY_KIND) == {k.value for k in KINDS}
    assert set(FACET_LABELS) == set(FacetKey)


@pytest.mark.parametrize("kind", KINDS)
def test_a_complete_item_passes(kind: BasicDesignKind | DetailDesignKind) -> None:
    item = (
        design_item(kind, "X", "summary", 1)
        if isinstance(kind, BasicDesignKind)
        else detail_item(kind, "X", "summary", 1)
    )
    assert validate_depth([item]) == []


@pytest.mark.parametrize("kind", KINDS)
def test_each_required_facet_is_named_when_missing(
    kind: BasicDesignKind | DetailDesignKind,
) -> None:
    item = (
        design_item(kind, "X", "summary", 1)
        if isinstance(kind, BasicDesignKind)
        else detail_item(kind, "X", "summary", 1)
    )
    bare = item.model_copy(update={"facets": [], "data_fields": []})
    errors = validate_depth([bare])
    depth = DEPTH_BY_KIND[kind.value]
    for key in depth.facets:
        assert any(f"facet {key.value} ({FACET_LABELS[key]}) is missing" in e for e in errors)
    assert any("no item fields" in e for e in errors) == (depth.min_fields > 0)
    assert all(e.startswith(f"item 1 ({kind.value})") for e in errors)


def test_processing_needs_enough_numbered_steps() -> None:
    item = design_item(BasicDesignKind.FUNCTION, "Register", "summary", 1)
    facets = [
        f if f.key is not FacetKey.PROCESSING else ItemFacet(key=f.key, body="1. Store it.")
        for f in item.facets
    ]
    errors = validate_depth([item.model_copy(update={"facets": facets})])
    assert errors == [
        "item 1 (function): facet processing (処理内容) has 1 step(s); write at least 2 numbered "
        "steps, one per line, in order"
    ]
    assert steps("1. a\n\n2. b\n") == 2


def test_an_open_facet_is_accepted_but_a_duplicate_is_not() -> None:
    item = design_item(BasicDesignKind.DATA_ENTITY, "勤怠", "勤怠を保持する。", 1)
    open_facet = ItemFacet(key=FacetKey.DATA_LIFECYCLE, body="保持期間は未定（SRSに記載なし）。")
    assert validate_depth([item.model_copy(update={"facets": [open_facet]})]) == []
    twice = item.model_copy(update={"facets": [open_facet, open_facet]})
    assert validate_depth([twice]) == [
        "item 1 (data_entity): facet data_lifecycle (データ保持・削除) appears twice; merge them"
    ]


def test_table_columns_need_a_type() -> None:
    item = detail_item(DetailDesignKind.DB_TABLE, "勤怠", "勤怠テーブル。", 1)
    untyped = item.model_copy(update={"data_fields": [ItemField(name="勤怠ID")]})
    assert validate_depth([untyped]) == ["item 1 (db_table): fields without data_type: 勤怠ID"]


def test_depth_view_prints_facets_and_fields_indented() -> None:
    item = design_item(BasicDesignKind.SCREEN, "Login", "summary", 1).model_copy(
        update={
            "facets": [ItemFacet(key=FacetKey.EVENTS, body="1. Load.\n2. Submit.")],
            "data_fields": [
                ItemField(name="email", role="input", data_type="string", required=True)
            ],
        }
    )
    assert depth_view(item) == [
        "    events: 1. Load.",
        "      2. Submit.",
        "    field email: input | string | required",
    ]


def test_full_depth_factory_matches_the_rules() -> None:
    depth = full_depth(DetailDesignKind.PROCESSING_STEP)
    facets = depth["facets"]
    assert isinstance(facets, list)
    assert [f.key for f in facets] == [FacetKey.PROCESSING, FacetKey.ERRORS]
