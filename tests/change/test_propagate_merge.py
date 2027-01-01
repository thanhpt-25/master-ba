"""Merged customer answers in propagation: a batch and the order (spec 63 section 2)."""

import datetime as dt
from pathlib import Path

import pytest

from masterba.change import (
    LifecycleError,
    RevisionPatch,
    approve_dr,
    new_dr,
    propagate_dr,
    propagate_many,
)
from masterba.change.lifecycle import MERGED_INTO, MERGES
from masterba.llm import FakeLLM
from masterba.models import QuestionDraft
from masterba.models.enums import DocType, DrStatus, DrTrigger
from masterba.questions import record_questions
from masterba.questions.answer import answer_question
from masterba.trace_store import (
    ProjectStore,
    get_decision_record,
    get_dr_extra,
)

TEMPLATES = Path(__file__).parents[2] / "templates"
EMPTY = RevisionPatch(operations=[], summary="nothing to change")


def answered(store: ProjectStore, text: str) -> str:
    [question] = record_questions(
        store, "RUN-0001", DocType.SRS, [QuestionDraft(refs=["REQ-0002"], text=text)]
    ).ids
    dr_id = answer_question(store, question, f"{text} yes", "alice").dr_id
    assert dr_id is not None
    return dr_id


def test_a_batch_revises_each_document_once_for_all_answers(chain: ProjectStore) -> None:
    answers = [answered(chain, f"Question {n}?") for n in range(3)]
    dr = new_dr(chain, DrTrigger.REQUIREMENT_CHANGE, "Change.", ["REQ-0002"], dt.date.today)
    change = approve_dr(chain, dr.id, "Ms. Sato", "Go.")[0]
    documents = len(change.affected_documents)
    llm = FakeLLM([EMPTY] * (2 * documents))

    result = propagate_many(chain, TEMPLATES, [*answers, change.id], llm)

    [merged, last] = [e.dr_id for e in result.entries]
    assert last == change.id and result.status == "done"
    assert (get_dr_extra(chain, merged, MERGES) or {})["drs"] == answers
    # one revision per document for the three answers, then one for the change
    assert len(llm.calls) == 2 * documents
    assert get_decision_record(chain, merged).status is DrStatus.PROPAGATED
    for answer in answers:
        assert get_decision_record(chain, answer).status is DrStatus.CLOSED
        assert get_dr_extra(chain, answer, MERGED_INTO) == merged


def test_a_change_that_waits_for_answers_is_refused_naming_the_merged_dr(
    chain: ProjectStore,
) -> None:
    answers = [answered(chain, f"Question {n}?") for n in range(2)]
    dr = new_dr(chain, DrTrigger.REQUIREMENT_CHANGE, "Change.", ["REQ-0002"], dt.date.today)
    change = approve_dr(chain, dr.id, "Ms. Sato", "Go.")[0]
    with pytest.raises(LifecycleError) as refused:
        propagate_dr(chain, TEMPLATES, change.id, FakeLLM([]))
    merged = get_dr_extra(chain, answers[0], MERGED_INTO)
    assert merged is not None and f"propagate {merged} first" in str(refused.value)
