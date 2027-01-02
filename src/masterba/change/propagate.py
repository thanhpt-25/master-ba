"""Propagation: revise the documents affected by an approved DR (spec 07 section 5)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from masterba.agents import QaReport, QaReview, checklist_path, load_checklist, review
from masterba.agents.qa_reviewer import revision_checks
from masterba.change.conflicts import (
    EXTRA as CONFLICTS,
)
from masterba.change.conflicts import (
    Conflict,
    candidates,
    conflict_lines,
    conflict_question,
    find_conflicts,
    remaining,
    split_conflicts,
    with_conflicts,
)
from masterba.change.diffview import diff_versions
from masterba.change.impact import Impact
from masterba.change.lifecycle import LifecycleError, mark_propagated, order_key
from masterba.change.links import links_for_document, missing_links
from masterba.change.patch import (
    PatchContext,
    RevisionPatch,
    apply_patch,
    max_item_number,
    refs_of,
    validate_patch,
)
from masterba.change.reviser import CHECKLIST_STEM, dr_text, patch_view, write_patch
from masterba.diff import ChangeType
from masterba.llm import LLM, LLMOutputError
from masterba.models import DecisionRecord, Payload, RequirementItem, payload_items
from masterba.models.enums import (
    DocStatus,
    DocType,
    DrStatus,
    DrTrigger,
    ItemStatus,
    PropagationMode,
    TeamRunStatus,
)
from masterba.models.ids import doc_id_of
from masterba.pipeline.brd import next_requirement_number
from masterba.questions.facts import attach_facts
from masterba.questions.ledger import record_questions, record_run_questions
from masterba.rendering import render_to_project
from masterba.team import RecordingLLM, Team, run_writer_review
from masterba.trace_store import (
    ProjectStore,
    add_document,
    add_requirement,
    add_trace_link,
    get_config,
    get_decision_record,
    get_document,
    get_dr_extra,
    get_trace_links,
    latest_documents,
    list_decision_records,
    list_requirements,
    list_reviews,
    save_decision_record,
    set_document_status,
    update_requirement,
    write_dr_extra,
)


@dataclass(frozen=True)
class DocOutcome:
    doc_id: str
    outcome: str  # "revised" | "unchanged" | "escalated"
    version: int | None
    run_id: str
    escalations: tuple[str, ...] = ()
    question_ids: tuple[str, ...] = ()


_STOPPED = ("escalated", "waiting_for_input")
# The document whose items each document has to cover, as in the stages.
_COVERS = {
    DocType.BASIC_DESIGN: DocType.SRS,
    DocType.TEST_ST: DocType.SRS,
    DocType.DETAIL_DESIGN: DocType.BASIC_DESIGN,
    DocType.TEST_IT: DocType.BASIC_DESIGN,
    DocType.TEST_UT: DocType.DETAIL_DESIGN,
}


@dataclass(frozen=True)
class PropagationResult:
    dr_id: str
    status: DrStatus
    documents: tuple[DocOutcome, ...]
    # Statements of the customer's documents that contradict a decision MasterBA took alone:
    # a person settles them (spec 49 section 2).
    left: tuple[Conflict, ...] = ()

    @property
    def escalated(self) -> bool:
        return any(d.outcome == "escalated" for d in self.documents)

    @property
    def stopped(self) -> bool:
        """A document escalated or is waiting for an answer, so propagation stopped there."""
        return self.escalated or self.waiting

    @property
    def waiting(self) -> bool:
        return any(d.outcome == "waiting_for_input" for d in self.documents)

    def to_json(self) -> dict[str, Any]:
        return {
            "dr_id": self.dr_id,
            "status": self.status.value,
            "documents": [
                {
                    "doc_id": d.doc_id,
                    "outcome": d.outcome,
                    "version": d.version,
                    "run_id": d.run_id,
                    "escalations": list(d.escalations),
                    "question_ids": list(d.question_ids),
                }
                for d in self.documents
            ],
            "conflicts_left": [c.model_dump() for c in self.left],
        }


def auto_propagates(store: ProjectStore, dr: DecisionRecord) -> bool:
    """True when an approved DR should be propagated without a second human action (spec 07 5.1)."""
    return (
        get_config(store).propagation_mode is PropagationMode.AUTO
        and dr.status is DrStatus.APPROVED
        and bool(dr.affected_documents)
        and dr.trigger is not DrTrigger.REVIEW_FEEDBACK
    )


def unsettled_before(
    store: ProjectStore, documents: Sequence[str], before: str | None = None
) -> list[tuple[str, list[str]]]:
    """Approved DRs older than `before` (all when None) that change one of `documents`.

    Such a DR has not finished propagating, so revising the same document now would build on
    a version it may still change (spec 07 section 5.3). Oldest first, with the shared documents.
    """
    wanted = set(documents)
    found: list[tuple[str, list[str]]] = []
    limit = order_key(store, before) if before is not None else None
    for other in sorted(list_decision_records(store), key=lambda d: order_key(store, d.id)):
        if limit is not None and (order_key(store, other.id) >= limit or other.id == before):
            continue
        shared = sorted(wanted & set(other.affected_documents))
        if other.status is DrStatus.APPROVED and shared:
            found.append((other.id, shared))
    return found


def order_problem(store: ProjectStore, dr: DecisionRecord) -> str | None:
    """Why `dr` may not be propagated yet, or None (spec 07 section 5.3).

    Customer answers it waits for are merged into one DR first (spec 63 section 2.3).
    """
    from masterba.questions.merge import merge_answers  # questions.answer imports change

    older = [d for d, _ in unsettled_before(store, dr.affected_documents, before=dr.id)]
    if len(older) > 1:
        merge_answers(store, among=older)
    waiting = unsettled_before(store, dr.affected_documents, before=dr.id)
    if not waiting:
        return None
    first, shared = waiting[0]
    return (
        f"{dr.id} waits for {first}, which is approved but not yet propagated and also changes "
        f"{', '.join(shared)}; propagate {first} first"
    )


def check_order(store: ProjectStore, dr: DecisionRecord) -> None:
    problem = order_problem(store, dr)
    if problem is not None:
        raise LifecycleError(problem)


def active_node_ids(store: ProjectStore) -> frozenset[str]:
    """Every active requirement and item id in the project (latest document versions)."""
    nodes = {r.id for r in list_requirements(store) if r.status is ItemStatus.ACTIVE}
    for _, content in latest_documents(store):
        nodes.update(i.item_id for i in payload_items(content) if i.status is ItemStatus.ACTIVE)
    return frozenset(nodes)


def _focus(dr: DecisionRecord, impact: Impact, doc_id: str) -> list[str]:
    own = [i for i in dr.impacted_items if i.startswith(f"{doc_id}#")]
    return list(dict.fromkeys([*own, *(e.node_id for e in impact.entries if e.doc_id == doc_id)]))


def _uncovered(doc_type: DocType, content: Payload, added: Collection[str]) -> list[str]:
    """The items added above this document that none of its active items names."""
    above = _COVERS.get(doc_type)
    if above is None:
        return []
    named = {r for i in payload_items(content) if i.status is ItemStatus.ACTIVE for r in refs_of(i)}
    return [i for i in added if i.startswith(f"DOC-{above.value}-") and i not in named]


def _empty_review() -> QaReview:
    return QaReview(QaReport(issues=[]), 0, 0, 1)


def _revise(
    store: ProjectStore,
    templates_root: Path,
    dr: DecisionRecord,
    impact: Impact,
    doc_id: str,
    upstream: Sequence[str],
    llm: LLM,
    qa_llm: LLM | None,
    against: Sequence[Conflict] = (),
    added: Collection[str] = (),
) -> DocOutcome:
    config = get_config(store)
    language = config.document_language
    document, content = get_document(store, doc_id)
    requirements: dict[str, RequirementItem] = {r.id: r for r in list_requirements(store)}
    ctx = PatchContext(
        doc_id=doc_id,
        doc_type=document.type,
        dr_id=dr.id,
        active_nodes=active_node_ids(store),
        next_req_number=next_requirement_number(list(requirements.values())),
    )
    checklist = revision_checks(load_checklist(checklist_path(CHECKLIST_STEM[document.type])))
    team = Team.open(
        store,
        document.type,
        config.max_rounds_for(document.type),
        config.token_budget_for(document.type),
        trigger=dr.id,
    )
    attach_facts(team)
    writer = RecordingLLM(llm, team, role="reviser")
    reviewer = RecordingLLM(qa_llm or llm, team, role="qa")
    focus = _focus(dr, impact, doc_id)
    upstream = [*upstream, *conflict_lines(against)]
    asked = False

    def gate(patch: RevisionPatch) -> list[str]:
        """The patch can be applied, and what it leaves open was left on purpose."""
        nonlocal asked
        problems = validate_patch(content, patch, ctx, requirements)
        if problems or asked:
            return problems
        revised = apply_patch(content, patch, ctx, requirements).content
        open_points = [
            f"{line} Correct it, or when it does not contradict {dr.id}, keep it and say why in "
            "`summary`."
            for line in conflict_lines(remaining(revised, against))
        ] + [
            f"{item} is new above this document and no item here names it. Name it in the item or "
            "test case that covers it, add what is missing, or say in `summary` why nothing is "
            "needed."
            for item in _uncovered(document.type, revised, added)
        ]
        asked = bool(open_points)
        return open_points

    upstream_text = f"{dr_text(dr)}\n\nChanges already made above this document:\n" + (
        "\n".join(upstream) or "(none)"
    )

    def review_patch(patch: RevisionPatch) -> QaReview:
        if not patch.operations:
            return _empty_review()
        result = apply_patch(content, patch, ctx, requirements)
        return review(
            reviewer,
            checklist=checklist,
            item_counts={doc_id: max_item_number(result.content)},
            upstream=upstream_text,
            draft_view=patch_view(result, content, patch),
            language=language,
        )

    patch = run_writer_review(
        team,
        write=lambda previous, feedback: write_patch(
            writer,
            dr=dr,
            doc_type=document.type,
            content=content,
            focus=focus,
            upstream_changes=upstream,
            language=language,
            previous=previous,
            feedback=feedback,
        ),
        gate=gate,
        review=review_patch,
    )
    if patch is None:
        run = team.finish(TeamRunStatus.ESCALATED)
        # The questions a reviewer raised get a home in the ledger (spec 13 section 3.1).
        recorded = record_run_questions(team, run)
        outcome = (
            "waiting_for_input" if run.status is TeamRunStatus.WAITING_FOR_INPUT else "escalated"
        )
        return DocOutcome(doc_id, outcome, None, run.run_id, tuple(run.escalations), recorded.ids)
    if not patch.operations:
        run = team.finish(TeamRunStatus.DONE)
        return DocOutcome(doc_id, "unchanged", None, run.run_id)

    result = apply_patch(content, patch, ctx, requirements)
    for requirement in result.new_requirements:
        add_requirement(store, requirement)
    for requirement in result.updated_requirements:
        update_requirement(store, requirement)
    version = document.version + 1
    # A review revision goes straight back to review (spec 15 section 5): it never writes a
    # draft that would pass the gate.
    for_review = dr.trigger is DrTrigger.REVIEW_FEEDBACK
    revised = document.model_copy(
        update={
            "version": version,
            "status": DocStatus.IN_REVIEW if for_review else DocStatus.DRAFT,
            "content_ref": f"json/{document.type.value.lower()}/{doc_id}.v{version}.json",
            "render_ref": None,
        }
    )
    add_document(store, revised, result.content)
    for link in missing_links(get_trace_links(store), links_for_document(result.content)):
        add_trace_link(store, link)
    render_to_project(store, doc_id, templates_root, version=version, revised_by=dr.id)
    if for_review:
        _supersede(store, templates_root, dr, doc_id, document.version)
    run = team.finish(TeamRunStatus.DONE)
    return DocOutcome(doc_id, "revised", version, run.run_id)


def _supersede(
    store: ProjectStore, templates_root: Path, dr: DecisionRecord, doc_id: str, version: int
) -> None:
    """Mark the rejected version superseded once its replacement is stored (spec 15 section 5)."""
    review = next((r.id for r in list_reviews(store) if r.dr_id == dr.id), dr.id)
    set_document_status(
        store,
        doc_id,
        version,
        DocStatus.SUPERSEDED,
        f"review({store.project_id}): supersede {doc_id} v{version} ({review})",
    )
    render_to_project(store, doc_id, templates_root, version=version)


def _summaries(store: ProjectStore, doc_id: str, version: int) -> tuple[list[str], list[str]]:
    """What the documents below are told about a revision, and the ids of its new items."""
    diff = diff_versions(store, doc_id, version - 1, version)
    items = {i.item_id: i for i in payload_items(get_document(store, doc_id, version)[1])}
    lines: list[str] = []
    added: list[str] = []
    for c in diff.changes:
        line = f"{doc_id} v{version}: {c.item_id} {c.change_type.value}"
        if c.field:
            line += f" {c.field}: {c.old!r} -> {c.new!r}"
        elif c.change_type is ChangeType.ADDED:
            line += f": {items[c.item_id].model_dump_json(exclude_defaults=True)}"
            added.append(c.item_id)
        lines.append(line)
    return lines, added


def _reach_conflicts(
    store: ProjectStore, dr: DecisionRecord, impact: Impact, llm: LLM
) -> tuple[DecisionRecord, Impact, tuple[Conflict, ...]]:
    """Add the documents that still say the opposite of the DR (spec 49 section 2), once per DR."""
    stored = get_dr_extra(store, dr.id, CONFLICTS)
    if stored is not None:
        return dr, impact, tuple(Conflict.model_validate(c) for c in stored["left"])
    # A review revision stays in its phase; a propagation under way keeps the documents it has.
    under_way = get_dr_extra(store, dr.id, "propagation") is not None
    if dr.trigger is DrTrigger.REVIEW_FEEDBACK or under_way or not impact.documents:
        return dr, impact, ()
    items = candidates(store, dr, impact)
    if not items:
        return dr, impact, ()
    config = get_config(store)
    stage = get_document(store, impact.documents[0])[0].type
    team = Team.open(store, stage, 1, config.token_budget_for(stage), trigger=dr.id)
    try:
        result = find_conflicts(RecordingLLM(llm, team, role="conflicts"), dr, items)
    except Exception as exc:
        if isinstance(exc, LLMOutputError):
            team.charge(exc.input_tokens + exc.output_tokens)
        team.finish(TeamRunStatus.ESCALATED)
        raise
    team.charge(result.input_tokens + result.output_tokens)
    found = result.value.conflicts
    team.finish(TeamRunStatus.DONE)
    ours, left = split_conflicts(dr, found)
    impact = with_conflicts(impact, ours)
    dr = dr.model_copy(update={"affected_documents": list(impact.documents)})
    extras = {
        "impact": impact.to_json(),
        CONFLICTS: {
            "found": [c.model_dump() for c in ours],
            "left": [c.model_dump() for c in left],
        },
    }
    save_decision_record(store, dr, "check conflicts of", extras)
    if left:
        drafts = [conflict_question(dr, c, config.document_language) for c in left]
        record_questions(store, team.run_id, stage, drafts)
    return dr, impact, tuple(left)


def propagate_dr(
    store: ProjectStore,
    templates_root: Path,
    dr_id: str,
    llm: LLM,
    *,
    qa_llm: LLM | None = None,
) -> PropagationResult:
    """Revise every affected document in V order; stops at the first escalation."""
    dr = get_decision_record(store, dr_id)
    if dr.status is not DrStatus.APPROVED:
        raise LifecycleError(f"{dr.id} is {dr.status.value}; only an approved DR can be propagated")
    stored = get_dr_extra(store, dr_id, "impact")
    if stored is None:
        raise LifecycleError(f"{dr.id} has no stored impact analysis")
    check_order(store, dr)
    dr, impact, left = _reach_conflicts(store, dr, Impact.from_json(stored), llm)
    check_order(store, dr)  # the documents may be more now
    checked = get_dr_extra(store, dr_id, CONFLICTS) or {"found": []}
    against = [Conflict.model_validate(c) for c in checked["found"]]
    progress: dict[str, Any] = get_dr_extra(store, dr_id, "propagation") or {"documents": {}}
    done: dict[str, Any] = dict(progress["documents"])
    upstream: list[str] = []
    added: list[str] = []

    def tell(doc_id: str, version: int) -> None:
        lines, new = _summaries(store, doc_id, version)
        upstream.extend(lines)
        added.extend(new)

    outcomes: list[DocOutcome] = []
    for doc_id in impact.documents:
        if doc_id in done:
            entry = done[doc_id]
            if entry["outcome"] == "revised":
                tell(doc_id, int(entry["version"]))
            outcomes.append(DocOutcome(doc_id, entry["outcome"], entry["version"], entry["run_id"]))
            continue
        ours = [c for c in against if doc_id_of(c.item_id) == doc_id]
        outcome = _revise(
            store, templates_root, dr, impact, doc_id, upstream, llm, qa_llm, ours, added
        )
        outcomes.append(outcome)
        if outcome.outcome in _STOPPED:
            return PropagationResult(dr_id, dr.status, tuple(outcomes), left)
        done[doc_id] = {
            "outcome": outcome.outcome,
            "version": outcome.version,
            "run_id": outcome.run_id,
        }
        write_dr_extra(
            store,
            dr_id,
            "propagation",
            {"documents": done},
            f"dr({store.project_id}): propagate {dr_id} {doc_id}",
        )
        if outcome.outcome == "revised" and outcome.version is not None:
            tell(doc_id, outcome.version)
    final = mark_propagated(store, dr)
    return PropagationResult(dr_id, final.status, tuple(outcomes), left)
