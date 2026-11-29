"""One DR at a time per document (spec 07 section 5.3)."""

import datetime as dt
from pathlib import Path

import pytest

from masterba.change import (
    LifecycleError,
    RevisionPatch,
    approve_dr,
    new_dr,
    order_problem,
    propagate_dr,
    propagate_many,
    unsettled_before,
)
from masterba.llm import FakeLLM
from masterba.models import DecisionRecord
from masterba.models.enums import DrStatus, DrTrigger
from masterba.trace_store import ProjectStore, get_decision_record

TEMPLATES = Path(__file__).parents[2] / "templates"
UT = "DOC-TEST_UT-0001"
IT = "DOC-TEST_IT-0001"
EMPTY = RevisionPatch(operations=[], summary="nothing to change")


def approved(store: ProjectStore, item: str = "REQ-0002") -> DecisionRecord:
    dr = new_dr(store, DrTrigger.REQUIREMENT_CHANGE, f"Change {item}.", [item], dt.date.today)
    return approve_dr(store, dr.id, "Ms. Sato", "Go ahead.")[0]


def test_a_later_dr_waits_for_an_older_one_on_a_shared_document(chain: ProjectStore) -> None:
    older, later = approved(chain, f"{UT}#item.1"), approved(chain)
    problem = order_problem(chain, later)
    assert problem == (
        f"{later.id} waits for {older.id}, which is approved but not yet propagated and also "
        f"changes {UT}; propagate {older.id} first"
    )
    llm = FakeLLM([])
    with pytest.raises(LifecycleError, match=f"propagate {older.id} first"):
        propagate_dr(chain, TEMPLATES, later.id, llm)
    assert llm.calls == []
    assert get_decision_record(chain, later.id).status is DrStatus.APPROVED
    assert order_problem(chain, older) is None  # the older one goes first

    propagate_dr(chain, TEMPLATES, older.id, FakeLLM([EMPTY]))
    assert order_problem(chain, later) is None


def test_drs_on_other_documents_do_not_wait(chain: ProjectStore) -> None:
    approved(chain, f"{UT}#item.1")
    other = approved(chain, f"{IT}#item.1")
    assert order_problem(chain, other) is None
    assert unsettled_before(chain, [IT]) == [(other.id, [IT])]
    assert unsettled_before(chain, [IT], before=other.id) == []


def test_a_batch_reports_a_dr_held_by_an_older_one_outside_it(chain: ProjectStore) -> None:
    older, later = approved(chain, f"{UT}#item.1"), approved(chain)
    result = propagate_many(chain, TEMPLATES, [later.id], FakeLLM([]))
    [entry] = result.entries
    assert (entry.outcome, result.status) == ("failed", "escalated")
    assert f"waits for {older.id}" in (entry.error or "")
