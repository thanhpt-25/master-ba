import pytest

from masterba.impl import ScannedFile, assign_code_units, next_code_number
from masterba.models import CodeIndex, CodeKind, Layer
from masterba.models.enums import ItemStatus


def _file(
    path: str, content: str, design_refs: tuple[str, ...] = (), test_ids: tuple[str, ...] = ()
) -> ScannedFile:
    return ScannedFile(
        path=path,
        sha256=(content * 64)[:64],
        kind=CodeKind.SOURCE,
        layer=Layer.DOMAIN,
        design_refs=design_refs,
        test_ids=test_ids,
    )


def test_new_files_get_ids_in_path_order() -> None:
    index = assign_code_units(CodeIndex(), [_file("b.ts", "b"), _file("a.ts", "a")])
    assert [(u.id, u.path) for u in index.units] == [("CODE-0001", "a.ts"), ("CODE-0002", "b.ts")]
    assert next_code_number(index) == 3


def test_ids_are_stable_moved_files_keep_theirs_and_numbers_are_never_reused() -> None:
    first = assign_code_units(CodeIndex(), [_file("a.ts", "a"), _file("b.ts", "b")])
    # a.ts moved to src/a.ts (same content), b.ts deleted, c.ts new.
    second = assign_code_units(first, [_file("src/a.ts", "a"), _file("c.ts", "c")])
    by_id = {u.id: u for u in second.units}
    assert by_id["CODE-0001"].path == "src/a.ts"
    assert by_id["CODE-0002"].status is ItemStatus.REMOVED
    assert by_id["CODE-0003"].path == "c.ts"
    # b.ts comes back: it gets a new number, the removed one is not revived.
    third = assign_code_units(
        second, [_file("src/a.ts", "a"), _file("c.ts", "c"), _file("b.ts", "b")]
    )
    assert {u.id: u.path for u in third.units if u.status is ItemStatus.ACTIVE} == {
        "CODE-0001": "src/a.ts",
        "CODE-0003": "c.ts",
        "CODE-0004": "b.ts",
    }


def test_trace_refs_are_sorted_and_deduplicated() -> None:
    scanned = _file(
        "a.ts",
        "a",
        design_refs=("DOC-DETAIL_DESIGN-0001#item.2", "DOC-DETAIL_DESIGN-0001#item.1"),
        test_ids=("TC-UT-0002", "TC-UT-0002"),
    )
    unit = assign_code_units(CodeIndex(), [scanned]).units[0]
    assert unit.design_refs == ["DOC-DETAIL_DESIGN-0001#item.1", "DOC-DETAIL_DESIGN-0001#item.2"]
    assert unit.test_ids == ["TC-UT-0002"]


def test_a_path_scanned_twice_is_refused() -> None:
    with pytest.raises(ValueError, match="twice"):
        assign_code_units(CodeIndex(), [_file("a.ts", "a"), _file("a.ts", "b")])
