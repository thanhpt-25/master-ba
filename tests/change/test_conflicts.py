"""A decision reaches what still says the opposite (spec 49 section 2)."""

import datetime as dt
import json

import pytest
from pydantic import BaseModel

from change.test_propagate import EMPTY, TEMPLATES
from masterba.agents import QaReport
from masterba.change import approve_dr, new_dr, propagate_dr
from masterba.change.conflicts import Conflict, ConflictReport, candidates, evidence
from masterba.change.impact import Impact
from masterba.change.patch import PatchOp, RevisionPatch
from masterba.llm import FakeLLM
from masterba.models import DecisionRecord
from masterba.models.enums import DrStatus, DrTrigger
from masterba.trace_store import (
    ProjectStore,
    get_decision_record,
    get_document,
    get_dr_extra,
    list_questions,
    query_impact,
)

DETAIL, UT = "DOC-DETAIL_DESIGN-0001", "DOC-TEST_UT-0001"
BASIC, SRS = "DOC-BASIC_DESIGN-0001", "DOC-SRS-0001"
ITEM = f"{DETAIL}#item.3"


def approved(
    store: ProjectStore, trigger: DrTrigger = DrTrigger.CLARIFICATION, item: str = ITEM
) -> DecisionRecord:
    dr = new_dr(store, trigger, "A reset needs no e-mail.", [item], dt.date.today)
    return approve_dr(store, dr.id, "Ms. Sato", "The search has no birth date.")[0]


def shown(store: ProjectStore, dr: DecisionRecord) -> dict[str, str]:
    impact = Impact.from_json(get_dr_extra(store, dr.id, "impact") or {})
    return candidates(store, dr, impact)


def of(found: dict[str, str], doc_id: str) -> str:
    return next(i for i in found if i.startswith(f"{doc_id}#"))


def quote(found: dict[str, str], item_id: str) -> Conflict:
    """A conflict that quotes a text field of the item."""
    data = json.loads(found[item_id])
    text = data.get("description") or data.get("statement") or data.get("expected")
    return Conflict(item_id=item_id, quote=str(text)[:20], reason="The decision removed it.")


def report(*found: Conflict) -> ConflictReport:
    return ConflictReport(conflicts=list(found))


def test_a_decision_in_the_middle_is_compared_with_what_stands_above(chain: ProjectStore) -> None:
    dr = approved(chain)
    assert dr.affected_documents == [DETAIL, UT]
    found = shown(chain, dr)
    above = {n.node_id for n in query_impact(chain, ITEM, "upstream")}
    assert above & set(found)
    tests = [i for i in found if i.startswith("DOC-TEST_")]
    assert tests and not set(tests) & above  # reached only by going up and down again
    assert not any(i.startswith((DETAIL, UT)) for i in found)  # revised anyway


def test_a_contradicting_document_is_revised_before_the_ones_below(chain: ProjectStore) -> None:
    dr = approved(chain)
    found = shown(chain, dr)
    basic, test = of(found, BASIC), of(found, "DOC-TEST_ST-0001")
    llm = FakeLLM([report(quote(found, basic), quote(found, test)), *[EMPTY] * 6])
    result = propagate_dr(chain, TEMPLATES, dr.id, llm)
    documents = [BASIC, "DOC-TEST_ST-0001", DETAIL, UT]
    assert result.status is DrStatus.PROPAGATED and result.left == ()
    assert [d.doc_id for d in result.documents] == documents
    assert get_decision_record(chain, dr.id).affected_documents == documents
    focus = llm.calls[1].user.split("<focus_items>")[1].split("</focus_items>")[0]
    assert focus.split() == [basic]
    # an empty patch goes back once with the quote, then the reviser's word stands
    said = quote(found, basic).quote
    assert f'still says "{said}"' in llm.calls[1].user
    assert "Correct it, or when it does not contradict" in llm.calls[2].user
    assert "<previous_patch>" not in llm.calls[3].user


def test_a_corrected_statement_is_not_asked_about_again(chain: ProjectStore) -> None:
    dr = approved(chain)
    found = shown(chain, dr)
    basic = of(found, BASIC)
    old = json.loads(found[basic])["description"]
    fix = PatchOp(
        op="update",
        item_id=basic,
        fields={"description": "The search has a name only."},
        reason=dr.id,
        drops=[old],
    )
    patch = RevisionPatch(operations=[fix], summary="s")
    llm = FakeLLM([report(quote(found, basic)), patch, QaReport(issues=[]), EMPTY, EMPTY])
    result = propagate_dr(chain, TEMPLATES, dr.id, llm)
    assert [d.outcome for d in result.documents] == ["revised", "unchanged", "unchanged"]
    assert "still says" in llm.calls[2].user  # the reviewer knows what had to change


def test_the_evidence_starts_with_the_case_that_is_named(chain: ProjectStore) -> None:
    above = of(shown(chain, approved(chain)), BASIC)
    lines = [json.loads(x) for x in evidence(chain, [above], ["see TC-ST-0002。"]).splitlines()]
    assert lines[0]["test_id"] == "TC-ST-0002" and lines[0]["steps"]
    ids = [x["item_id"] for x in lines]
    assert any(i.startswith(SRS) for i in ids) and above not in ids
    assert len(ids) == len(set(ids))


def test_no_conflict_adds_no_document(chain: ProjectStore) -> None:
    dr = approved(chain)
    result = propagate_dr(chain, TEMPLATES, dr.id, FakeLLM([report(), EMPTY, EMPTY]))
    assert [d.doc_id for d in result.documents] == [DETAIL, UT]


def test_an_answer_without_evidence_is_dropped(chain: ProjectStore) -> None:
    dr = approved(chain)
    basic = of(shown(chain, dr), BASIC)
    wrong = report(
        Conflict(item_id=basic, quote="nobody wrote this", reason="x"),
        Conflict(item_id=ITEM, quote="reset", reason="not shown"),
    )
    result = propagate_dr(chain, TEMPLATES, dr.id, FakeLLM([wrong, EMPTY, EMPTY]))
    assert [d.doc_id for d in result.documents] == [DETAIL, UT]


def test_a_decision_of_masterba_asks_about_a_requirement(chain: ProjectStore) -> None:
    dr = approved(chain, DrTrigger.DESIGN_GAP)
    found = shown(chain, dr)
    srs = of(found, SRS)
    before = get_document(chain, SRS)[0].version
    result = propagate_dr(
        chain, TEMPLATES, dr.id, FakeLLM([report(quote(found, srs)), EMPTY, EMPTY])
    )
    assert [d.doc_id for d in result.documents] == [DETAIL, UT]
    assert [c.item_id for c in result.left] == [srs]
    assert get_document(chain, SRS)[0].version == before
    [question] = [q for q in list_questions(chain) if dr.id in q.text]
    assert question.refs == [srs]
    assert result.to_json()["conflicts_left"][0]["item_id"] == srs


def test_the_check_is_paid_for_once(chain: ProjectStore) -> None:
    dr = approved(chain)
    found = shown(chain, dr)
    script: list[BaseModel | Exception] = [report(quote(found, of(found, BASIC)))]
    with pytest.raises(AssertionError, match="no more queued"):  # stopped after the check
        propagate_dr(chain, TEMPLATES, dr.id, FakeLLM(script))
    result = propagate_dr(chain, TEMPLATES, dr.id, FakeLLM([EMPTY] * 4))
    assert [d.doc_id for d in result.documents] == [BASIC, DETAIL, UT]


@pytest.mark.parametrize("item", ["REQ-0002", f"{UT}#item.1"])
def test_a_requirement_or_a_test_case_needs_no_check(chain: ProjectStore, item: str) -> None:
    """Nothing stands above a requirement, and a test case follows its design."""
    assert shown(chain, approved(chain, item=item)) == {}


def test_the_check_is_counted_in_its_run(chain: ProjectStore) -> None:
    """Spec 51 section 5."""
    dr = approved(chain)
    propagate_dr(chain, TEMPLATES, dr.id, FakeLLM([report(), EMPTY, EMPTY]))
    runs = sorted((chain.path / "runs").glob("RUN-????/team-summary.json"))
    used = [json.loads(p.read_text(encoding="utf-8")) for p in runs]
    assert [r["tokens_used"] for r in used if r["trigger"] == dr.id] == [150, 150, 150]
