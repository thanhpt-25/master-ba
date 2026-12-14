from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from masterba.models import (
    BoundedContext,
    CodeIndex,
    CodeKind,
    CodeUnit,
    DomainElement,
    DomainKind,
    DomainModel,
    Layer,
    Slice,
    SlicePlan,
    StackChoice,
)
from masterba.models.ids import BcId, CodeId, DomainRef, NodeId, SliceId

SHA = "a" * 64
DD = "DOC-DETAIL_DESIGN-0001#item.1"


@pytest.mark.parametrize(
    ("tp", "good", "bad"),
    [
        (CodeId, "CODE-0007", "CODE-7"),
        (BcId, "BC-02", "BC-2"),
        (DomainRef, "BC-02#aggregate.1", "BC-02#table.1"),
        (DomainRef, "BC-02#value_object.3", "BC-02#value_object.0"),
        (SliceId, "SL-04", "SL-4"),
        (NodeId, "CODE-0001", "CODE-01"),
    ],
)
def test_implementation_ids(tp: Any, good: str, bad: str) -> None:
    adapter: TypeAdapter[str] = TypeAdapter(tp)
    assert adapter.validate_python(good) == good
    with pytest.raises(ValidationError):
        adapter.validate_python(bad)


def _unit(unit_id: str, path: str, **extra: Any) -> CodeUnit:
    return CodeUnit(
        id=unit_id, path=path, kind=CodeKind.SOURCE, layer=Layer.DOMAIN, sha256=SHA, **extra
    )


def test_code_index_rejects_duplicate_ids_and_active_paths() -> None:
    with pytest.raises(ValidationError, match="duplicate code unit id"):
        CodeIndex(units=[_unit("CODE-0001", "a.ts"), _unit("CODE-0001", "b.ts")])
    with pytest.raises(ValidationError, match="share a path"):
        CodeIndex(units=[_unit("CODE-0001", "a.ts"), _unit("CODE-0002", "a.ts")])
    removed = _unit("CODE-0001", "a.ts", status="removed")
    assert len(CodeIndex(units=[removed, _unit("CODE-0002", "a.ts")]).units) == 2


def test_code_unit_path_is_relative() -> None:
    with pytest.raises(ValidationError):
        _unit("CODE-0001", "/etc/passwd")


def _element(ref: str, kind: DomainKind, **extra: Any) -> DomainElement:
    return DomainElement(ref=ref, kind=kind, name=ref, design_refs=[DD], **extra)


def test_domain_element_kind_must_match_its_ref() -> None:
    with pytest.raises(ValidationError, match="is not a entity"):
        _element("BC-01#aggregate.1", DomainKind.ENTITY)
    with pytest.raises(ValidationError, match="names no aggregate"):
        _element("BC-01#repository.1", DomainKind.REPOSITORY)


def test_domain_model_checks_contexts_and_aggregates() -> None:
    order = _element("BC-01#aggregate.1", DomainKind.AGGREGATE, invariants=["total >= 0"])
    repo = _element("BC-01#repository.1", DomainKind.REPOSITORY, aggregate="BC-01#aggregate.1")
    model = DomainModel(contexts=[BoundedContext(id="BC-01", name="注文", elements=[order, repo])])
    assert [e.ref for e in model.elements()] == ["BC-01#aggregate.1", "BC-01#repository.1"]
    with pytest.raises(ValidationError, match="is not in BC-02"):
        BoundedContext(id="BC-02", name="x", elements=[order])
    dangling = _element("BC-01#repository.1", DomainKind.REPOSITORY, aggregate="BC-01#aggregate.9")
    with pytest.raises(ValidationError, match="unknown aggregate"):
        DomainModel(contexts=[BoundedContext(id="BC-01", name="x", elements=[dangling])])
    with pytest.raises(ValidationError, match="duplicate bounded context"):
        DomainModel(
            contexts=[BoundedContext(id="BC-01", name="a"), BoundedContext(id="BC-01", name="b")]
        )


def _slice(slice_id: str, *depends: str) -> Slice:
    return Slice(id=slice_id, title=slice_id, design_refs=[DD], depends_on=list(depends))


def test_slice_plan_depends_only_on_earlier_slices() -> None:
    assert len(SlicePlan(slices=[_slice("SL-01"), _slice("SL-02", "SL-01")]).slices) == 2
    with pytest.raises(ValidationError, match="later or unknown"):
        SlicePlan(slices=[_slice("SL-01", "SL-02"), _slice("SL-02")])
    with pytest.raises(ValidationError, match="duplicate slice"):
        SlicePlan(slices=[_slice("SL-01"), _slice("SL-01")])


def test_stack_choice_profile_id() -> None:
    assert StackChoice(profile="nestjs-react").options == {}
    with pytest.raises(ValidationError):
        StackChoice(profile="NestJS React")
