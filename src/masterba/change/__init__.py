"""Change management: Decision Records, impact analysis, patches and propagation (spec 07)."""

from masterba.change.batch import BatchEntry, BatchResult, approved_dr_ids, propagate_many
from masterba.change.diffview import DocumentDiff, dr_diff, rows
from masterba.change.impact import V_ORDER, Impact, ImpactEntry, analyse_impact
from masterba.change.lifecycle import (
    LifecycleError,
    approve_dr,
    close_dr,
    dr_from_run,
    new_dr,
    reject_dr,
)
from masterba.change.links import links_for_document, missing_links
from masterba.change.patch import (
    PatchContext,
    PatchError,
    PatchOp,
    PatchResult,
    RevisionPatch,
    apply_patch,
    validate_patch,
)
from masterba.change.propagate import (
    DocOutcome,
    PropagationResult,
    auto_propagates,
    check_order,
    order_problem,
    propagate_dr,
    unsettled_before,
)

__all__ = [
    "V_ORDER",
    "BatchEntry",
    "BatchResult",
    "DocOutcome",
    "DocumentDiff",
    "Impact",
    "ImpactEntry",
    "LifecycleError",
    "PatchContext",
    "PatchError",
    "PatchOp",
    "PatchResult",
    "PropagationResult",
    "RevisionPatch",
    "analyse_impact",
    "apply_patch",
    "approved_dr_ids",
    "auto_propagates",
    "check_order",
    "approve_dr",
    "close_dr",
    "dr_diff",
    "dr_from_run",
    "links_for_document",
    "missing_links",
    "new_dr",
    "order_problem",
    "propagate_dr",
    "propagate_many",
    "reject_dr",
    "rows",
    "unsettled_before",
    "validate_patch",
]
