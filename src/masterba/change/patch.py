"""Revision patches: change a document without regenerating it (spec 07 section 4).

`apply_patch` is a pure function; untouched items stay identical, ids are stable, and a removed
item's number is never reused.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator

from masterba.models import (
    PAYLOAD_BY_TYPE,
    BasicDesignItem,
    BrdItem,
    DetailDesignItem,
    DocumentSection,
    Payload,
    PayloadItem,
    RequirementItem,
    SrsItem,
    TestCaseItem,
    payload_items,
    payload_sections,
)
from masterba.models.base import FrozenModel
from masterba.models.enums import DocType, ItemStatus, ReqCategory, SectionKey
from masterba.models.ids import ItemRef
from masterba.models.payloads import LEVEL_BY_TEST_TYPE
from masterba.rendering.bindings import item_class

# kb_citations included: only a stage run checks a citation against its knowledge block
# (spec 12), and the reviser gets no block, so a revision keeps them as they are.
IDENTITY_FIELDS = frozenset(
    {"item_id", "status", "test_id", "level", "requirement_id", "kb_citations"}
)
_ITEM_NUMBER = re.compile(r"#item\.(\d+)$")


class PatchOp(FrozenModel):
    op: Literal["update", "add", "remove", "section"]
    item_id: ItemRef | None = None
    # The section a "section" operation rewrites (spec 07 section 4.3).
    section: SectionKey | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=1)
    # Deletions on purpose: the sentences an update drops, or the item id a remove drops
    # (spec 07 section 4.2). Anything dropped and not named here is refused by the gate.
    drops: list[str] = Field(default_factory=list)

    @field_validator("item_id", "section", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        # Models fill an unused id with "" (seen live with a section operation, 2026-12-10).
        return None if value == "" else value


class RevisionPatch(FrozenModel):
    operations: list[PatchOp] = Field(default_factory=list)
    summary: str = Field(min_length=1)


class PatchError(ValueError):
    """The patch cannot be applied; `errors` has one message per problem."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class PatchContext:
    doc_id: str
    doc_type: DocType
    dr_id: str
    active_nodes: frozenset[str]
    next_req_number: int


@dataclass(frozen=True)
class ChangedItem:
    item_id: str
    op: str
    reason: str
    before: PayloadItem | DocumentSection | None
    after: PayloadItem | DocumentSection | None


@dataclass(frozen=True)
class PatchResult:
    content: Payload
    changes: tuple[ChangedItem, ...]
    new_requirements: tuple[RequirementItem, ...]
    updated_requirements: tuple[RequirementItem, ...]


def section_name(doc_id: str, key: SectionKey) -> str:
    """How a section change is named in gate errors and the QA view."""
    return f"{doc_id}#{key.value}"


def item_number(item_id: str) -> int:
    found = _ITEM_NUMBER.search(item_id)
    return int(found[1]) if found else 0


def max_item_number(content: Payload) -> int:
    return max((item_number(i.item_id) for i in payload_items(content)), default=0)


def refs_of(item: PayloadItem) -> list[str]:
    """References an item makes to other nodes (only these are checked for existence)."""
    if isinstance(item, SrsItem):
        return [item.requirement_id, *item.derives_from]
    if isinstance(item, BasicDesignItem):
        return list(item.realizes)
    if isinstance(item, DetailDesignItem):
        return list(item.refines)
    if isinstance(item, TestCaseItem):
        return list(item.verifies)
    return []


def _next_test_number(items: list[PayloadItem]) -> int:
    numbers = [int(i.test_id.rsplit("-", 1)[1]) for i in items if isinstance(i, TestCaseItem)]
    return max(numbers, default=0) + 1


_SYSTEM_FIELDS = {"item_id", "status", "test_id", "level"}
# A patch has no knowledge block: citations an `add` sets cannot be checked, so they are dropped
# (spec 38 section 7).
_DROPPED_FIELDS = {"kb_citations"}


def _filled(op: PatchOp) -> dict[str, Any]:
    """The fields of an operation without a system field that is blank (spec 38 section 7).

    The writer copies the shape of an item, so it sends `kb_citations: []` in every operation;
    a blank value changes nothing and is not a claim to assign a system field.
    """
    blank: tuple[Any, ...] = (None, "", [], {})
    return {
        k: v
        for k, v in op.fields.items()
        if not (k in IDENTITY_FIELDS | _SYSTEM_FIELDS | _DROPPED_FIELDS and v in blank)
    }


class _Applier:
    """The running state of one `apply_patch` call; each operation is one method."""

    def __init__(
        self,
        content: Payload,
        ctx: PatchContext,
        requirements: Mapping[str, RequirementItem],
    ) -> None:
        self.ctx = ctx
        self.requirements = requirements
        self.cls = item_class(ctx.doc_type)
        self.allowed = set(self.cls.model_fields) - IDENTITY_FIELDS
        self.items: list[PayloadItem] = list(payload_items(content))
        self.index = {i.item_id: n for n, i in enumerate(self.items)}
        self.errors: list[str] = []
        self.changes: list[ChangedItem] = []
        self.new_reqs: list[RequirementItem] = []
        self.updated_reqs: dict[str, RequirementItem] = {}
        self.touched: set[str] = set()
        self.sections: list[DocumentSection] = list(payload_sections(content))
        self.next_number = max_item_number(content) + 1
        self.next_req = ctx.next_req_number

    def add(self, label: str, op: PatchOp) -> None:
        fields = _filled(op)
        bad = sorted(set(fields) & _SYSTEM_FIELDS)
        if bad:
            self.errors.append(f"{label}: fields {bad} are assigned by the system")
            return
        ctx = self.ctx
        item_id = f"{ctx.doc_id}#item.{self.next_number}"
        data: dict[str, Any] = {
            k: v for k, v in fields.items() if k != "category" and k not in _DROPPED_FIELDS
        }
        data["item_id"] = item_id
        category = op.fields.get("category", ReqCategory.FUNCTIONAL.value)
        if ctx.doc_type is DocType.BRD:
            data["requirement_id"] = f"REQ-{self.next_req:04d}"
            data.setdefault("source_ref", ctx.dr_id)
        if ctx.doc_type in LEVEL_BY_TEST_TYPE:
            level = LEVEL_BY_TEST_TYPE[ctx.doc_type]
            data["level"] = level.value
            data["test_id"] = f"TC-{level.value}-{_next_test_number(self.items):04d}"
        try:
            created = self.cls.model_validate(data)
            if isinstance(created, BrdItem):
                self.new_reqs.append(
                    RequirementItem(
                        id=created.requirement_id,
                        source_ref=created.source_ref,
                        text=created.description,
                        category=ReqCategory(category),
                    )
                )
                self.next_req += 1
        except (ValidationError, ValueError) as exc:
            self.errors.append(f"{label}: {exc}")
            return
        self.items.append(created)
        self.index[item_id] = len(self.items) - 1
        self.next_number += 1
        self.changes.append(ChangedItem(item_id, "add", op.reason, None, created))
        self.touched.add(item_id)

    def _target(self, label: str, op: PatchOp) -> PayloadItem | None:
        """The active item an update or remove names, or None after recording why not."""
        target = op.item_id
        if target is None or target not in self.index:
            self.errors.append(f"{label}: {target} is not an item of {self.ctx.doc_id}")
            return None
        if target in self.touched:
            self.errors.append(f"{label}: {target} is changed twice in one patch")
            return None
        before = self.items[self.index[target]]
        if before.status is not ItemStatus.ACTIVE:
            self.errors.append(f"{label}: {target} is not active")
            return None
        self.touched.add(target)
        return before

    def _updated(self, label: str, op: PatchOp, before: PayloadItem) -> PayloadItem | None:
        fields = _filled(op)
        unknown = sorted(set(fields) - self.allowed)
        if unknown or not fields:
            self.errors.append(
                f"{label}: cannot change {unknown or 'nothing'}; allowed: {sorted(self.allowed)}"
            )
            return None
        try:
            return self.cls.model_validate({**before.model_dump(mode="json"), **fields})
        except (ValidationError, ValueError) as exc:
            self.errors.append(f"{label}: {exc}")
            return None

    def change(self, label: str, op: PatchOp) -> None:
        before = self._target(label, op)
        if before is None:
            return
        if op.op == "remove":
            after: PayloadItem | None = before.model_copy(update={"status": ItemStatus.REMOVED})
        else:
            after = self._updated(label, op, before)
        if after is None:
            return
        self.items[self.index[before.item_id]] = after
        self.changes.append(ChangedItem(before.item_id, op.op, op.reason, before, after))
        if isinstance(before, BrdItem) and isinstance(after, BrdItem):
            self._sync_requirement(op, before, after)

    def _sync_requirement(self, op: PatchOp, before: BrdItem, after: BrdItem) -> None:
        """A BRD item's requirement follows its removal or new description."""
        req = self.requirements.get(before.requirement_id)
        if req is None:
            return
        if op.op == "remove":
            self.updated_reqs[req.id] = req.model_copy(update={"status": ItemStatus.REMOVED})
        elif after.description != before.description:
            self.updated_reqs[req.id] = req.model_copy(update={"text": after.description})

    def section(self, label: str, op: PatchOp) -> None:
        keys = [s.key for s in self.sections]
        if op.section is None or op.section not in keys:
            self.errors.append(
                f"{label}: {op.section} is not a section of {self.ctx.doc_id}; "
                f"sections: {[k.value for k in keys]}"
            )
            return
        name = section_name(self.ctx.doc_id, op.section)
        if name in self.touched:
            self.errors.append(f"{label}: {name} is changed twice in one patch")
            return
        body = op.fields.get("body")
        if set(op.fields) != {"body"} or not isinstance(body, str) or not body.strip():
            self.errors.append(f"{label}: a section operation gives only a non-empty body")
            return
        n = keys.index(op.section)
        before = self.sections[n]
        after = before.model_copy(update={"body": body})
        self.sections[n] = after
        self.touched.add(name)
        self.changes.append(ChangedItem(name, op.op, op.reason, before, after))

    def check_references(self) -> None:
        """Every active changed item may refer only to active nodes or items of this patch."""
        own = {c.item_id for c in self.changes if c.after is not None}
        for change in self.changes:
            final = change.after
            if not isinstance(final, PayloadItem) or final.status is not ItemStatus.ACTIVE:
                continue
            for ref in refs_of(final):
                if ref not in self.ctx.active_nodes and ref not in own:
                    self.errors.append(f"{change.item_id}: reference {ref} is not an active node")


def apply_patch(
    content: Payload,
    patch: RevisionPatch,
    ctx: PatchContext,
    requirements: Mapping[str, RequirementItem],
) -> PatchResult:
    """Apply `patch` to `content`; raises `PatchError` listing every problem found."""
    run = _Applier(content, ctx, requirements)
    for n, op in enumerate(patch.operations, start=1):
        label = f"operation {n} ({op.op})"
        if op.op == "add":
            run.add(label, op)
        elif op.op == "section":
            run.section(label, op)
        else:
            run.change(label, op)
    run.check_references()
    if run.errors:
        raise PatchError(run.errors)
    update: dict[str, Any] = {"items": run.items}
    if run.sections:
        update["sections"] = run.sections
    new_content = content.model_copy(update=update)
    assert isinstance(new_content, PAYLOAD_BY_TYPE[ctx.doc_type])
    return PatchResult(
        new_content, tuple(run.changes), tuple(run.new_reqs), tuple(run.updated_reqs.values())
    )


def validate_patch(
    content: Payload,
    patch: RevisionPatch,
    ctx: PatchContext,
    requirements: Mapping[str, RequirementItem],
) -> list[str]:
    """Deterministic gate: the problems that stop a patch from being applied (empty = fine)."""
    from masterba.change.losses import undeclared_drops  # losses imports this module

    try:
        result = apply_patch(content, patch, ctx, requirements)
    except PatchError as exc:
        return exc.errors
    return undeclared_drops(patch, result.changes)
