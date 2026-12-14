"""Assign `CODE-####` ids to the files of the workspace (spec 44 section 2.2).

The ID Stability Rule applies as to document items: a file keeps its id across runs, a moved
file (same content, new path) keeps its id, a deleted file stays in the index as `removed`, and
no number is ever used twice.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from masterba.models import CodeIndex, CodeKind, CodeUnit, Layer
from masterba.models.enums import ItemStatus

_CODE_NUMBER = re.compile(r"^CODE-(\d{4})$")


@dataclass(frozen=True)
class ScannedFile:
    """What code read from one workspace file (the trace header and test ids, not the model)."""

    path: str
    sha256: str
    kind: CodeKind
    layer: Layer
    design_refs: tuple[str, ...] = ()
    test_ids: tuple[str, ...] = ()
    domain_refs: tuple[str, ...] = field(default=())


def next_code_number(index: CodeIndex) -> int:
    numbers = [int(m.group(1)) for u in index.units if (m := _CODE_NUMBER.match(u.id))]
    return max(numbers, default=0) + 1


def _unit(unit_id: str, scanned: ScannedFile) -> CodeUnit:
    return CodeUnit(
        id=unit_id,
        path=scanned.path,
        kind=scanned.kind,
        layer=scanned.layer,
        design_refs=sorted(set(scanned.design_refs)),
        test_ids=sorted(set(scanned.test_ids)),
        domain_refs=sorted(set(scanned.domain_refs)),
        sha256=scanned.sha256,
    )


def assign_code_units(previous: CodeIndex, files: Sequence[ScannedFile]) -> CodeIndex:
    """Return the new index for the files now in the workspace.

    Matching order: same path; else same content as a vanished file (a move); else a new id.
    """
    paths = [f.path for f in files]
    if len(paths) != len(set(paths)):
        raise ValueError("a path is scanned twice")
    active = {u.path: u for u in previous.units if u.status is ItemStatus.ACTIVE}
    current = set(paths)
    vanished = {u.sha256: u for u in active.values() if u.path not in current}
    next_number = next_code_number(previous)
    kept: dict[str, CodeUnit] = {}
    for scanned in sorted(files, key=lambda f: f.path):
        old = active.get(scanned.path) or vanished.pop(scanned.sha256, None)
        if old is None:
            unit_id = f"CODE-{next_number:04d}"
            next_number += 1
        else:
            unit_id = old.id
        kept[unit_id] = _unit(unit_id, scanned)
    units = list(kept.values())
    for old in previous.units:
        if old.id in kept:
            continue
        units.append(old.model_copy(update={"status": ItemStatus.REMOVED}))
    return CodeIndex(units=sorted(units, key=lambda u: u.id))
