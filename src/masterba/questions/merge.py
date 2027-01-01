"""Customer answers that wait for the same documents go into them together (spec 63 section 2).

Each answer is an approved `clarification` DR (spec 13 section 4). Propagating them one by one
revises every affected document once per answer; here the waiting ones become one DR, with no
model call, so each document is revised once for all of them.
"""

import datetime as dt
from collections.abc import Collection, Sequence

from masterba.change.impact import analyse_impact
from masterba.change.lifecycle import MERGED_INTO, MERGES, Clock, approve_dr, new_dr, order_key
from masterba.models import DecisionRecord
from masterba.models.enums import DrStatus, DrTrigger, QuestionStatus
from masterba.trace_store import (
    ProjectStore,
    get_config,
    get_dr_extra,
    list_decision_records,
    list_questions,
    save_decision_record,
    write_dr_extra,
)


def _plain(text: str) -> str:
    return " ".join(text.split())


def waiting_answers(store: ProjectStore, among: Collection[str] | None = None) -> list[str]:
    """The answer DRs that may be merged, oldest first (spec 63 section 2.1)."""
    answers = {
        q.dr_id
        for q in list_questions(store)
        if q.status is QuestionStatus.ANSWERED and q.dr_id is not None
    }
    found: list[str] = []
    for dr in sorted(list_decision_records(store), key=lambda d: d.id):
        if (
            dr.id in answers
            and (among is None or dr.id in among)
            and dr.trigger is DrTrigger.CLARIFICATION
            and dr.status is DrStatus.APPROVED
            and dr.affected_documents
            and get_dr_extra(store, dr.id, "impact") is not None
            and get_dr_extra(store, dr.id, "propagation") is None
            and get_dr_extra(store, dr.id, MERGES) is None
        ):
            found.append(dr.id)
    return found


def _records(store: ProjectStore, ids: Sequence[str]) -> list[DecisionRecord]:
    by_id = {d.id: d for d in list_decision_records(store)}
    return [by_id[i] for i in ids]


def _groups(store: ProjectStore, ids: Sequence[str]) -> list[list[str]]:
    """The waiting answers in runs that no other approved DR on their documents splits.

    An answer newer than a change on the same documents stays after it, so merging never
    moves an answer before a decision that was made before it (spec 63 section 2.2).
    """
    answers = set(ids)
    pending = sorted(
        (
            d
            for d in list_decision_records(store)
            if d.status is DrStatus.APPROVED and get_dr_extra(store, d.id, "impact") is not None
        ),
        key=lambda d: (order_key(store, d.id), d.id),
    )
    groups: list[list[str]] = [[]]
    documents: set[str] = set()
    for dr in pending:
        if dr.id in answers:
            groups[-1].append(dr.id)
            documents |= set(dr.affected_documents)
        elif groups[-1] and documents & set(dr.affected_documents):
            groups.append([])
            documents = set()
    return [g for g in groups if len(g) > 1]


def _merge(store: ProjectStore, ids: Sequence[str], today: Clock) -> DecisionRecord:
    records = _records(store, ids)
    question_of = {q.dr_id: q for q in list_questions(store) if q.dr_id in ids}
    asked = [question_of[d.id].id for d in records]
    lines = [
        f"{question_of[d.id].id} ({d.id}): {_plain(question_of[d.id].text)} -> "
        f"{_plain(d.decision or '')}"
        for d in records
    ]
    items = list(dict.fromkeys(i for d in records for i in d.impacted_items))
    description = f"Customer answers {', '.join(asked)} ({', '.join(ids)})"
    merged = new_dr(store, DrTrigger.CLARIFICATION, description, items, today)
    write_dr_extra(
        store,
        merged.id,
        MERGES,
        {"drs": list(ids), "questions": asked},
        f"dr({store.project_id}): merge {', '.join(ids)} into {merged.id}",
    )
    approvers = "; ".join(dict.fromkeys(d.approver for d in records if d.approver))
    merged, _ = approve_dr(
        store,
        merged.id,
        approvers or "MasterBA",
        "\n".join(lines),
        f"Merges {', '.join(ids)}: each document is revised once for all of them (spec 63)",
    )
    for dr in records:
        closed = dr.model_copy(update={"status": DrStatus.CLOSED})
        save_decision_record(store, closed, f"merge into {merged.id}", {MERGED_INTO: merged.id})
    return merged


def merge_answers(
    store: ProjectStore,
    among: Collection[str] | None = None,
    today: Clock = dt.date.today,
) -> list[DecisionRecord]:
    """One approved DR per run of two or more waiting answers; none when turned off."""
    if not get_config(store).merge_answers:
        return []
    return [_merge(store, g, today) for g in _groups(store, waiting_answers(store, among))]


def _question_documents(store: ProjectStore, refs_of: Sequence[str]) -> set[str]:
    return set(analyse_impact(store, refs_of, DrTrigger.CLARIFICATION).documents)


def held_back(store: ProjectStore, dr: DecisionRecord) -> str | None:
    """Why an answer in an `auto` project waits: other open questions reach its documents.

    None when it may go now (spec 63 section 2.3).
    """
    if not get_config(store).merge_answers or dr.id not in waiting_answers(store):
        return None
    from masterba.questions.answer import impact_items

    mine = set(dr.affected_documents)
    waiting: list[str] = []
    shared: set[str] = set()
    for question in list_questions(store):
        if question.status is not QuestionStatus.OPEN:
            continue
        items = impact_items(store, question)
        reached = mine & _question_documents(store, items) if items else set()
        if reached:
            waiting.append(question.id)
            shared |= reached
    if not waiting:
        return None
    return (
        f"{dr.id} waits for the answers to {', '.join(waiting)} on {', '.join(sorted(shared))}; "
        "the answers go into the documents together"
    )


def to_propagate(store: ProjectStore, dr_id: str) -> tuple[str | None, str | None]:
    """The DR an approval in an `auto` project propagates now, or why it waits.

    An answer waits while other open questions reach its documents; the last one merges the
    waiting answers and propagates the merged DR (spec 63 section 2.3).
    """
    dr = next((d for d in list_decision_records(store) if d.id == dr_id), None)
    if dr is None or dr.id not in waiting_answers(store):
        return dr_id, None
    note = held_back(store, dr)
    if note is not None:
        return None, note
    for merged in merge_answers(store):
        if dr_id in (get_dr_extra(store, merged.id, MERGES) or {}).get("drs", []):
            return merged.id, None
    return dr_id, None


__all__ = ["held_back", "merge_answers", "to_propagate", "waiting_answers"]
