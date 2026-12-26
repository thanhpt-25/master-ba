"""What a Decision Record changed for the code: the change set and the affected slices.

Spec 44 section 10.1. Compares the documents the code was built from (`code/baseline.json`)
with their latest versions by item, then maps the changed items onto the slice plan. No model
is asked.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import Field

from masterba.diff import Classification, diff_documents
from masterba.diff.changes import ChangeType
from masterba.impl.workspace import code_dir
from masterba.models import BasicDesignItem, DetailDesignItem, Slice, SlicePlan, TestSpecContent
from masterba.models.base import FrozenModel
from masterba.models.enums import ItemStatus, Level
from masterba.models.ids import RunId
from masterba.trace_store import ProjectStore, document_versions, get_document

BASELINE_FILE = "baseline.json"
SLICE_PLAN_FILE = "slice-plan.json"
IGNORED = frozenset({Classification.RESULT_ONLY, Classification.REWORDED_ONLY})
NOTE_LIMIT = 400
MAX_NOTES = 8
MAX_LINKS = 3  # SRS item -> Basic Design item -> Detail Design item, and one to spare


class Baseline(FrozenModel):
    """`code/baseline.json`: the run that last made the code and the documents it used."""

    run_id: RunId
    upstream: dict[str, int] = Field(default_factory=dict)


def baseline_path(store: ProjectStore) -> Path:
    return code_dir(store.path) / BASELINE_FILE


def slice_plan_path(store: ProjectStore) -> Path:
    return code_dir(store.path) / SLICE_PLAN_FILE


def write_baseline(store: ProjectStore, run_id: str, upstream: dict[str, int]) -> Path:
    path = baseline_path(store)
    data = Baseline(run_id=run_id, upstream=dict(sorted(upstream.items())))
    path.write_text(data.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def read_baseline(store: ProjectStore) -> Baseline | None:
    path = baseline_path(store)
    if not path.is_file():
        return None
    return Baseline.model_validate_json(path.read_text(encoding="utf-8"))


def write_slice_plan(store: ProjectStore, plan: SlicePlan) -> Path:
    path = slice_plan_path(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(plan.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def read_slice_plan(store: ProjectStore) -> SlicePlan | None:
    path = slice_plan_path(store)
    if not path.is_file():
        return None
    return SlicePlan.model_validate_json(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class ChangeSet:
    """The items that differ between the baseline versions and the latest ones."""

    changed: frozenset[str] = frozenset()  # modified or removed item references
    added: frozenset[str] = frozenset()
    changed_tests: frozenset[str] = frozenset()  # test case ids among the changed
    # added test cases: id -> the references they verify
    added_cases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # added detail items: reference -> the items they refine
    added_refines: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # added ST cases: they run end to end and belong to no slice
    added_system: frozenset[str] = frozenset()
    # active design item -> the items it realizes or refines, in the latest versions
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    notes: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class ChangePlan:
    """The slices a DR affects, the refreshed plan and what no slice can take."""

    dr_id: str
    plan: SlicePlan
    affected: tuple[str, ...]
    uncovered: tuple[str, ...]
    changed_tests: frozenset[str]
    notes: dict[str, list[str]]
    added_system: frozenset[str] = frozenset()

    @property
    def nothing(self) -> bool:
        """No slice to build again and no new ST case to run."""
        return not self.affected and not self.added_system

    def to_json(self) -> dict[str, Any]:
        return {
            "dr_id": self.dr_id,
            "affected": list(self.affected),
            "uncovered": list(self.uncovered),
            "changed_tests": sorted(self.changed_tests),
            "added_system": sorted(self.added_system),
        }


def _short(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= NOTE_LIMIT else text[: NOTE_LIMIT - 1] + "…"


def _links(store: ProjectStore, doc_id: str) -> dict[str, tuple[str, ...]]:
    """Each active design item of the latest version to what it realizes or refines."""
    if not document_versions(store, doc_id):
        return {}
    _, content = get_document(store, doc_id)
    found: dict[str, tuple[str, ...]] = {}
    for item in content.items:
        if isinstance(item, BasicDesignItem) and item.status is ItemStatus.ACTIVE:
            found[item.item_id] = tuple(item.realizes)
        elif isinstance(item, DetailDesignItem) and item.status is ItemStatus.ACTIVE:
            found[item.item_id] = tuple(item.refines)
    return found


def _below(links: dict[str, tuple[str, ...]], refs: Iterable[str]) -> set[str]:
    """`refs` and the design items that realize or refine them, at most MAX_LINKS away."""
    found = set(refs)
    for _ in range(MAX_LINKS):
        more = {item for item, above in links.items() if found & set(above)} - found
        if not more:
            break
        found |= more
    return found


def change_set(
    store: ProjectStore, upstream: dict[str, int], doc_ids: tuple[str, ...]
) -> ChangeSet:
    """Compare each document with its version in `upstream`; result and rewording are ignored."""
    changed: set[str] = set()
    added: set[str] = set()
    changed_tests: set[str] = set()
    added_cases: dict[str, tuple[str, ...]] = {}
    added_refines: dict[str, tuple[str, ...]] = {}
    added_system: set[str] = set()
    links: dict[str, tuple[str, ...]] = {}
    notes: dict[str, list[str]] = {}
    for doc_id in doc_ids:
        links.update(_links(store, doc_id))
        old_version = upstream.get(doc_id)
        versions = document_versions(store, doc_id)
        if old_version is None or not versions or versions[-1] == old_version:
            continue
        _, old = get_document(store, doc_id, old_version)
        _, new = get_document(store, doc_id)
        test_ids: dict[str, str] = {}
        verifies: dict[str, tuple[str, ...]] = {}
        system: set[str] = set()
        refines: dict[str, tuple[str, ...]] = {}
        for payload in (old, new):
            if isinstance(payload, TestSpecContent):
                for case in payload.items:
                    test_ids[case.item_id] = case.test_id
                    verifies[case.item_id] = tuple(case.verifies)
                    if case.level is Level.ST:
                        system.add(case.item_id)
            else:
                for item in payload.items:
                    if isinstance(item, BasicDesignItem | DetailDesignItem):
                        refines[item.item_id] = tuple(getattr(item, "refines", ()))
        for change in diff_documents(old, new):
            if change.classification in IGNORED:
                continue
            ref = change.item_id
            if change.change_type is ChangeType.ADDED:
                added.add(ref)
                if ref in system:
                    added_system.add(test_ids[ref])
                elif ref in test_ids:
                    added_cases[test_ids[ref]] = verifies.get(ref, ())
                else:
                    added_refines[ref] = refines.get(ref, ())
                    notes.setdefault(ref, ["added"])  # spec 47 section 6.22
                continue
            changed.add(ref)
            if ref in test_ids:
                changed_tests.add(test_ids[ref])
            lines = notes.setdefault(ref, [])
            if len(lines) < MAX_NOTES:
                if change.change_type is ChangeType.REMOVED:
                    lines.append("removed")
                else:
                    lines.append(f"{change.field}: {_short(change.old)} -> {_short(change.new)}")
    return ChangeSet(
        frozenset(changed),
        frozenset(added),
        frozenset(changed_tests),
        added_cases,
        added_refines,
        frozenset(added_system),
        links,
        notes,
    )


def plan_change(dr_id: str, plan: SlicePlan, changes: ChangeSet) -> ChangePlan:
    """Map the change set onto the plan: affected slices, the refreshed plan, uncovered items."""
    slices = [s.model_copy(deep=True) for s in plan.slices]
    affected: set[str] = set()
    uncovered: list[str] = []
    tests = set(changes.changed_tests)
    for item in slices:
        if set(item.design_refs) & changes.changed or set(item.test_ids) & changes.changed_tests:
            affected.add(item.id)

    def taker(refs: tuple[str, ...], ref: str = "") -> Slice | None:
        """The slice that holds one of `refs`, else the last (affected) one below them."""
        direct = next((s for s in slices if set(s.design_refs) & set(refs)), None)
        if direct is not None:
            return direct
        below = _below(changes.links, {*refs, ref} - {""})
        reached = [s for s in slices if set(s.design_refs) & below]
        return next(iter([s for s in reached if s.id in affected][-1:] or reached[-1:]), None)

    for ref, refined in sorted(changes.added_refines.items()):
        owner = taker(refined, ref)
        if owner is None:
            uncovered.append(ref)
            continue
        owner.design_refs.append(ref)
        affected.add(owner.id)
    for test_id, verified in sorted(changes.added_cases.items()):
        owner = taker(verified)
        if owner is None:
            uncovered.append(test_id)
            continue
        owner.test_ids.append(test_id)
        tests.add(test_id)
        affected.add(owner.id)
    refreshed = SlicePlan(slices=slices, first_path=plan.first_path)
    order = [s.id for s in refreshed.slices]
    return ChangePlan(
        dr_id,
        refreshed,
        tuple(i for i in order if i in affected),
        tuple(uncovered),
        frozenset(tests | changes.added_system),
        changes.notes,
        changes.added_system,
    )
