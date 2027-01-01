"""Customer answers that wait for the same documents are merged into one DR (spec 63 section 2)."""

import datetime as dt

from masterba.change import approve_dr, new_dr, order_problem
from masterba.change.lifecycle import MERGED_INTO, MERGES, order_key
from masterba.models import DecisionRecord, QuestionDraft
from masterba.models.enums import DocType, DrStatus, DrTrigger, PropagationMode
from masterba.questions import confirmed_facts, facts, record_questions
from masterba.questions.answer import answer_question
from masterba.questions.merge import merge_answers, to_propagate, waiting_answers
from masterba.trace_store import (
    ProjectStore,
    get_config,
    get_decision_record,
    get_dr_extra,
    get_question,
    set_config,
    write_dr_extra,
)

TODAY = dt.date(2027, 1, 1)


def ask(store: ProjectStore, text: str, *refs: str) -> str:
    return record_questions(
        store, "RUN-0001", DocType.SRS, [QuestionDraft(refs=list(refs), text=text)]
    ).ids[0]


def answered(store: ProjectStore, text: str, reply: str, *refs: str, by: str = "alice") -> str:
    question = ask(store, text, *refs)
    dr_id = answer_question(store, question, reply, by, today=lambda: TODAY).dr_id
    assert dr_id is not None
    return dr_id


def question_of(store: ProjectStore, dr_id: str) -> str:
    return get_decision_record(store, dr_id).description.partition(":")[0]


def change(store: ProjectStore, item: str = "REQ-0002") -> DecisionRecord:
    dr = new_dr(store, DrTrigger.REQUIREMENT_CHANGE, f"Change {item}.", [item], lambda: TODAY)
    return approve_dr(store, dr.id, "Ms. Sato", "Go ahead.")[0]


def configure(store: ProjectStore, **update: object) -> None:
    set_config(store, get_config(store).model_copy(update=update))


def test_two_answers_on_the_same_documents_become_one_approved_dr(chain: ProjectStore) -> None:
    first = answered(chain, "Does the limit count business days?", "Business days.", "REQ-0002")
    second = answered(
        chain, "Who may reset it?", "Only the user.", "REQ-0002", "REQ-0001", by="bob"
    )
    assert waiting_answers(chain) == [first, second]

    [merged] = merge_answers(chain, today=lambda: TODAY)

    assert merged.trigger is DrTrigger.CLARIFICATION and merged.status is DrStatus.APPROVED
    q1, q2 = question_of(chain, first), question_of(chain, second)
    assert merged.description == f"Customer answers {q1}, {q2} ({first}, {second})"
    assert merged.decision == (
        f"{q1} ({first}): Does the limit count business days? -> Business days.\n"
        f"{q2} ({second}): Who may reset it? -> Only the user."
    )
    assert merged.impacted_items == ["REQ-0002", "REQ-0001"]
    assert merged.approver == "alice; bob"
    assert merged.rationale is not None and first in merged.rationale
    assert set(merged.affected_documents) >= set(
        get_decision_record(chain, first).affected_documents
    )
    assert get_dr_extra(chain, merged.id, MERGES) == {
        "drs": [first, second],
        "questions": [q1, q2],
    }
    assert get_dr_extra(chain, merged.id, "impact") is not None
    for dr_id in (first, second):
        assert get_decision_record(chain, dr_id).status is DrStatus.CLOSED
        assert get_dr_extra(chain, dr_id, MERGED_INTO) == merged.id
    assert get_question(chain, q1).dr_id == first  # the ledger keeps the DR of each answer
    # Each answer is a confirmed fact once, under its own DR; the merged DR is not listed.
    assert [f.dr_id for f in confirmed_facts(chain)] == [first, second]
    assert waiting_answers(chain) == []


def test_the_two_names_of_the_extra_agree() -> None:
    assert facts.MERGES == MERGES


def test_a_lone_answer_and_dr_that_is_no_answer_are_not_merged(chain: ProjectStore) -> None:
    answered(chain, "Does the limit count business days?", "Business days.", "REQ-0002")
    other = new_dr(chain, DrTrigger.CLARIFICATION, "Run RUN-0004 escalated", ["REQ-0002"])
    approve_dr(chain, other.id, "MasterBA", "Decided by the run.")
    assert merge_answers(chain) == []
    assert get_decision_record(chain, other.id).status is DrStatus.APPROVED


def test_an_answer_that_began_to_propagate_or_reaches_nothing_waits_alone(
    chain: ProjectStore,
) -> None:
    begun = answered(chain, "First?", "Yes.", "REQ-0002")
    write_dr_extra(chain, begun, "propagation", {"documents": {}}, "dr(PRJ-001): begun")
    answered(chain, "Second?", "No.")  # no reference: a confirmed fact only
    answered(chain, "Third?", "Maybe.", "REQ-0002")
    assert merge_answers(chain) == []


def test_a_change_between_answers_keeps_its_place(chain: ProjectStore) -> None:
    a1 = answered(chain, "A1?", "1.", "REQ-0002")
    a2 = answered(chain, "A2?", "2.", "REQ-0002")
    between = change(chain)
    b1 = answered(chain, "B1?", "3.", "REQ-0002")
    b2 = answered(chain, "B2?", "4.", "REQ-0002")

    first, second = merge_answers(chain)

    assert (get_dr_extra(chain, first.id, MERGES) or {})["drs"] == [a1, a2]
    assert (get_dr_extra(chain, second.id, MERGES) or {})["drs"] == [b1, b2]
    assert order_key(chain, first.id) == a1 < between.id < order_key(chain, second.id) == b1
    # the change waits for the answers before it, and the later answers wait for the change
    shared = sorted(set(first.affected_documents) & set(between.affected_documents))
    assert order_problem(chain, get_decision_record(chain, between.id)) == (
        f"{between.id} waits for {first.id}, which is approved but not yet propagated and also "
        f"changes {', '.join(shared)}; propagate {first.id} first"
    )
    waits = order_problem(chain, get_decision_record(chain, second.id))
    assert waits is not None and f"waits for {first.id}" in waits


def test_a_change_that_waits_for_answers_names_one_merged_dr(chain: ProjectStore) -> None:
    answers = [answered(chain, f"Q{n}?", f"{n}.", "REQ-0002") for n in range(3)]
    later = change(chain)
    problem = order_problem(chain, get_decision_record(chain, later.id))
    merged = [d for d in answers if get_dr_extra(chain, d, MERGED_INTO)]
    assert merged == answers
    into = get_dr_extra(chain, answers[0], MERGED_INTO)
    assert problem is not None and problem.startswith(f"{later.id} waits for {into},")


def test_nothing_is_merged_when_the_project_turns_it_off(chain: ProjectStore) -> None:
    configure(chain, merge_answers=False)
    first = answered(chain, "A?", "1.", "REQ-0002")
    answered(chain, "B?", "2.", "REQ-0002")
    assert merge_answers(chain) == []
    assert to_propagate(chain, first) == (first, None)


def test_in_auto_mode_an_answer_waits_for_the_other_questions_on_its_documents(
    chain: ProjectStore,
) -> None:
    configure(chain, propagation_mode=PropagationMode.AUTO)
    still = ask(chain, "Still open?", "REQ-0002")
    nothing = ask(chain, "Open but about nothing stored?")
    first = answered(chain, "A?", "1.", "REQ-0002")

    target, note = to_propagate(chain, first)

    assert target is None and note is not None
    assert note.startswith(f"{first} waits for the answers to {still} on ")
    assert note.endswith("the answers go into the documents together")
    assert nothing not in note  # a question with no reference holds nothing back

    last = answer_question(chain, still, "Yes.", "alice", today=lambda: TODAY).dr_id
    assert last is not None
    target, note = to_propagate(chain, last)
    assert note is None and target is not None
    assert (get_dr_extra(chain, target, MERGES) or {})["drs"] == [first, last]


def test_a_dr_that_is_no_waiting_answer_goes_as_before(chain: ProjectStore) -> None:
    dr = change(chain)
    assert to_propagate(chain, dr.id) == (dr.id, None)
