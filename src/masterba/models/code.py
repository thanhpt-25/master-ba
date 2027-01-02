"""Contracts of the Implementation phase (spec 44 sections 2 to 4).

Code assigns every id (`CODE-####`, `BC-##`, `<BC>#<kind>.<n>`, `SL-##`); the model never does.
"""

from enum import StrEnum
from typing import Any, Self

from pydantic import Field, model_validator

from masterba.models.base import FrozenModel
from masterba.models.enums import ItemStatus
from masterba.models.ids import BcId, CodeId, DomainRef, DrId, ItemRef, RunId, SliceId, TcId


class CodeKind(StrEnum):
    SOURCE = "source"
    TEST = "test"
    CONFIG = "config"


class Layer(StrEnum):
    """The DDD layers of spec 44 (`domain` depends on nothing else)."""

    DOMAIN = "domain"
    APPLICATION = "application"
    INFRASTRUCTURE = "infrastructure"
    INTERFACE = "interface"
    FRONTEND = "frontend"
    TEST = "test"
    OTHER = "other"


class CodeUnit(FrozenModel):
    """One file of the generated workspace. The path is not the id: a moved file keeps its id."""

    id: CodeId
    path: str = Field(min_length=1, pattern=r"^[^/\\][^\\]*$")
    kind: CodeKind
    layer: Layer
    status: ItemStatus = ItemStatus.ACTIVE
    design_refs: list[ItemRef] = Field(default_factory=list)
    test_ids: list[TcId] = Field(default_factory=list)
    domain_refs: list[DomainRef] = Field(default_factory=list)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CodeIndex(FrozenModel):
    """`code/index.json`: every code unit ever assigned, removed ones included."""

    units: list[CodeUnit] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = [u.id for u in self.units]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate code unit id")
        paths = [u.path for u in self.units if u.status is ItemStatus.ACTIVE]
        if len(paths) != len(set(paths)):
            raise ValueError("two active code units share a path")
        return self


class DomainKind(StrEnum):
    AGGREGATE = "aggregate"
    ENTITY = "entity"
    VALUE_OBJECT = "value_object"
    EVENT = "event"
    REPOSITORY = "repository"
    SERVICE = "service"


class DomainElement(FrozenModel):
    ref: DomainRef
    kind: DomainKind
    name: str = Field(min_length=1)
    description: str = ""
    # For an aggregate: its invariants; for a repository: the aggregate it stores.
    invariants: list[str] = Field(default_factory=list)
    aggregate: DomainRef | None = None
    design_refs: list[ItemRef] = Field(min_length=1)

    @model_validator(mode="after")
    def _kind_matches_ref(self) -> Self:
        if self.ref.split("#", 1)[1].split(".", 1)[0] != self.kind.value:
            raise ValueError(f"{self.ref} is not a {self.kind.value}")
        if self.kind is DomainKind.REPOSITORY and self.aggregate is None:
            raise ValueError(f"repository {self.ref} names no aggregate")
        return self


class BoundedContext(FrozenModel):
    id: BcId
    name: str = Field(min_length=1)
    description: str = ""
    elements: list[DomainElement] = Field(default_factory=list)

    @model_validator(mode="after")
    def _elements_belong(self) -> Self:
        for element in self.elements:
            if not element.ref.startswith(f"{self.id}#"):
                raise ValueError(f"{element.ref} is not in {self.id}")
        return self


class DomainModel(FrozenModel):
    """`code/domain-model.json`, written by the architect (spec 44 section 4.1)."""

    contexts: list[BoundedContext] = Field(min_length=1)

    def elements(self) -> list[DomainElement]:
        return [e for c in self.contexts for e in c.elements]

    @model_validator(mode="after")
    def _refs(self) -> Self:
        refs = [e.ref for e in self.elements()]
        if len(refs) != len(set(refs)):
            raise ValueError("duplicate domain element ref")
        ids = [c.id for c in self.contexts]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate bounded context id")
        known = set(refs)
        for element in self.elements():
            if element.aggregate is not None and element.aggregate not in known:
                raise ValueError(f"{element.ref} names an unknown aggregate {element.aggregate}")
        return self


class Slice(FrozenModel):
    """One vertical slice: a use case, or a screen with its API."""

    id: SliceId
    title: str = Field(min_length=1)
    domain_refs: list[DomainRef] = Field(default_factory=list)
    design_refs: list[ItemRef] = Field(min_length=1)
    test_ids: list[TcId] = Field(default_factory=list)
    depends_on: list[SliceId] = Field(default_factory=list)


class SlicePlan(FrozenModel):
    """The order of the TDD work; a slice may depend only on earlier slices."""

    slices: list[Slice] = Field(min_length=1)
    # The slices that are built and proven first (spec 47 section 5.1); empty: no first path.
    first_path: list[SliceId] = Field(default_factory=list)

    @model_validator(mode="after")
    def _order(self) -> Self:
        seen: set[str] = set()
        for item in self.slices:
            if item.id in seen:
                raise ValueError(f"duplicate slice {item.id}")
            later = [d for d in item.depends_on if d not in seen]
            if later:
                raise ValueError(f"{item.id} depends on later or unknown slices {later}")
            seen.add(item.id)
        return self


class StackChoice(FrozenModel):
    """`code/stack.json`: the profile the user picked and its options (spec 44 section 3)."""

    profile: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    options: dict[str, str] = Field(default_factory=dict)


class CaseReport(FrozenModel):
    """One test case in a run's report: its result, its test files and the code it covers."""

    test_id: TcId
    level: str
    result: str  # passed, failed, error, skipped, manual or not_run
    reason: str = ""  # why a manual case is manual (spec 47 section 4)
    seconds: float = 0.0
    slice_id: SliceId | None = None
    test_files: list[str] = Field(default_factory=list)
    code_units: list[CodeId] = Field(default_factory=list)


class SliceReport(FrozenModel):
    id: SliceId
    title: str
    red_attempts: int = 0
    green_attempts: int = 0
    upgraded: list[str] = Field(default_factory=list)
    review_rounds: int = 0
    questions: int = 0
    gate_failures: int = 0
    advisories: list[str] = Field(default_factory=list)
    # Spec 67 section 4: the fix notes of earlier slices shown to this one, and the keys of
    # those it was stopped for all the same.
    carried: list[str] = Field(default_factory=list)
    repeated: list[str] = Field(default_factory=list)
    # Spec 68 section 2: the keys of the fix notes the slice made (the ledger reads them).
    fixed: list[str] = Field(default_factory=list)


class RtmRow(FrozenModel):
    """Requirement -> design -> code -> test -> result, one row per test case (spec 44 2.3)."""

    requirements: list[str] = Field(default_factory=list)
    design_refs: list[ItemRef] = Field(default_factory=list)
    code_units: list[CodeId] = Field(default_factory=list)
    test_id: TcId
    result: str


class AutonomousDecision(FrozenModel):
    """A Decision Record the decision agent made and approved (spec 45 section 2.2)."""

    dr_id: DrId
    status: str
    description: str
    decision: str | None = None
    rationale: str | None = None
    source: str | None = None


class CallTotals(FrozenModel):
    """The model calls of a run summed by stage, role, slice or cause (spec 47 section 3)."""

    by: str  # stage, role, slice or cause
    name: str
    calls: int = 0
    refused: int = 0  # answers a gate refused, unreadable ones and calls with no answer
    chars: int = 0  # characters sent
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0  # of `tokens_in`, read from the prompt cache
    seconds: float = 0.0


class RunCost(FrozenModel):
    """What the calls of a run cost by the price table of the work tree (spec 56 section 3)."""

    currency: str
    total: float = 0.0
    by_model: dict[str, float] = Field(default_factory=dict)
    unpriced: list[str] = Field(default_factory=list)  # in no total
    cache_priced_as_input: list[str] = Field(default_factory=list)  # no `cache_read` price


class CodeReport(FrozenModel):
    """`code/reports/RUN-####.json`: what one implementation run built and proved (spec 44 s. 9)."""

    run_id: RunId
    profile: str
    options: dict[str, str] = Field(default_factory=dict)
    run_at: str
    cases: list[CaseReport] = Field(default_factory=list)
    # passed / failed / error / skipped / not_run counts per level (UT, IT, ST).
    totals: dict[str, dict[str, int]] = Field(default_factory=dict)
    coverage_min: float = 0.0
    coverage_layers: dict[str, float] = Field(default_factory=dict)
    coverage_contexts: dict[str, float] = Field(default_factory=dict)
    coverage_files: dict[str, float] = Field(default_factory=dict)
    slices: list[SliceReport] = Field(default_factory=list)
    system: dict[str, Any] = Field(default_factory=dict)
    tokens_by_model: dict[str, int] = Field(default_factory=dict)
    tokens_by_role: dict[str, int] = Field(default_factory=dict)
    rtm: list[RtmRow] = Field(default_factory=list)
    # Spec 45 section 2.2: the DRs MasterBA made for this run and the slices it split.
    decisions: list[AutonomousDecision] = Field(default_factory=list)
    replanned: list[SliceId] = Field(default_factory=list)
    # Spec 47 section 3: what the run paid for, and how often it stopped, by class.
    calls: list[CallTotals] = Field(default_factory=list)
    stops: dict[str, int] = Field(default_factory=dict)
    # Spec 56: what the calls cost, when the work tree has a price table.
    cost: RunCost | None = None
