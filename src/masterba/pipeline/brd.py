"""BRD stage: intake -> writer/QA team -> ids -> trace store -> Excel (specs 03 and 04)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from masterba.agents import (
    BrdDraft,
    brd_draft_view,
    checklist_path,
    load_checklist,
    number_lines,
    review,
    uncovered_lines,
    validate_draft,
    write_brd,
)
from masterba.agents.requirements_analyst import intake_lines
from masterba.agents.sections import line_range, to_content, validate_sections
from masterba.guard import Injection, find_injections, hidden_text, refuse_injection, refuse_secret
from masterba.intake import intake_name, intake_text
from masterba.knowledge import open_session
from masterba.lessons.prompt import with_lessons
from masterba.llm import LLM
from masterba.models import (
    BrdContent,
    BrdItem,
    Document,
    QuestionDraft,
    RequirementItem,
    TraceLink,
)
from masterba.models.enums import DocStatus, DocType, LinkType, ReviewStage, TeamRunStatus
from masterba.pipeline.stage import (
    TEMPLATE_ID,
    KnowledgeOpener,
    Resume,
    StageResult,
    attach_knowledge,
    checkpoint_draft,
    checkpoint_feedback,
    kb_block,
    kb_citations,
    kb_gate,
    kb_refs,
    kb_text,
    keeps_blocking,
    open_team,
    stage_result,
    store_document,
)
from masterba.quality import StyleFeedback, lint_brd_draft
from masterba.rendering import render_to_project
from masterba.review import check_stage_start
from masterba.team import RecordingLLM, run_writer_review
from masterba.trace_store import (
    DuplicateIdError,
    InvalidDocumentError,
    NotFoundError,
    ProjectStore,
    add_intake,
    add_requirement,
    add_trace_link,
    get_config,
    get_intake,
    list_requirements,
)
from masterba.trace_store.store import normalize_text

BRD_DOC_ID = "DOC-BRD-0001"
MAX_INTAKE_CHARS = 200_000


@dataclass(frozen=True)
class BrdArtifacts:
    requirements: tuple[RequirementItem, ...]
    document: Document
    content: BrdContent
    links: tuple[TraceLink, ...]


def next_requirement_number(existing: Sequence[RequirementItem]) -> int:
    """First number after the highest used one; removed requirements still count as used."""
    return max((int(r.id.removeprefix("REQ-")) for r in existing), default=0) + 1


def citation(intake_ref: str, start: int, end: int) -> str:
    return f"{intake_ref}#L{start}-L{end}"


def assign_ids(
    draft: BrdDraft, *, project_id: str, intake_ref: str, first_req_number: int
) -> BrdArtifacts:
    """Pure id assignment: the model never chooses an id."""
    requirements: list[RequirementItem] = []
    items: list[BrdItem] = []
    links: list[TraceLink] = []
    for offset, req in enumerate(draft.requirements):
        req_id = f"REQ-{first_req_number + offset:04d}"
        item_ref = f"{BRD_DOC_ID}#item.{offset + 1}"
        source = citation(intake_ref, req.start_line, req.end_line)
        requirements.append(
            RequirementItem(
                id=req_id, source_ref=source, text=req.description, category=req.category
            )
        )
        items.append(
            BrdItem(
                item_id=item_ref,
                requirement_id=req_id,
                title=req.title,
                description=req.description,
                scope=req.scope,
                source_ref=source,
                kb_citations=req.kb_citations,
            )
        )
        links.append(TraceLink(from_id=req_id, to_id=item_ref, link_type=LinkType.REALIZES))
    document = Document(
        id=BRD_DOC_ID,
        type=DocType.BRD,
        version=1,
        status=DocStatus.DRAFT,
        template_id=TEMPLATE_ID,
        content_ref=f"json/brd/{BRD_DOC_ID}.v1.json",
        project_id=project_id,
    )
    content = BrdContent(
        items=items, sections=to_content(draft.sections, lambda s: _intake_source(intake_ref, s))
    )
    return BrdArtifacts(tuple(requirements), document, content, tuple(links))


def _intake_source(intake_ref: str, source: str) -> str:
    lines = line_range(source)
    if lines is None:  # the gate refuses such a draft; keep the text rather than guess
        return source
    return citation(intake_ref, *lines)


def _store_intake(store: ProjectStore, name: str, text: str, reuse: bool) -> str:
    """Return the stored (normalised) intake text, committing it first when it is new."""
    try:
        stored = get_intake(store, name)
    except NotFoundError:
        add_intake(store, name, text)
        return get_intake(store, name)
    if not reuse:
        raise DuplicateIdError(f"intake {name} already exists; pass --reuse-intake to use it again")
    if stored != normalize_text(text):
        raise InvalidDocumentError(f"stored intake {name} differs from the given file")
    return stored


ACCEPT_HINT = "run the stage again with --accept-injection, or confirm it on the dashboard"


def intake_injections(intake_file: Path, text: str) -> list[Injection]:
    """What spec 65 finds in the intake text and, for Word and Excel, in its hidden parts."""
    hidden = (
        hidden_text(intake_file.name, intake_file.read_bytes())
        if intake_file.suffix.lower() in (".docx", ".xlsx")
        else []
    )
    return [*find_injections(text), *hidden]


def run_brd(
    store: ProjectStore,
    templates_root: Path,
    llm: LLM,
    intake_file: Path,
    *,
    qa_llm: LLM | None = None,
    reuse_intake: bool = False,
    resume: Resume | None = None,
    knowledge: KnowledgeOpener = open_session,
    accept_injection: bool = False,
) -> StageResult:
    """Run the BRD stage as a writer + QA team; business artifacts are written only when done.

    `accept_injection`: a person has read what the rules of spec 65 found in the intake.
    """
    check_stage_start(store, ReviewStage.BRD)
    # Word, PDF and Excel are converted to Markdown; the stored intake is that text (spec 19).
    name = intake_name(intake_file.name)
    text = intake_text(intake_file)
    refuse_secret(text, "the intake")  # spec 30 section 3.2, before any model call
    if resume is None and not accept_injection:  # spec 65 section 3.1; a resume was accepted
        refuse_injection(intake_injections(intake_file, text), "the intake", ACCEPT_HINT)
    if len(text) > MAX_INTAKE_CHARS:
        raise InvalidDocumentError(f"intake is longer than {MAX_INTAKE_CHARS} characters")
    # A resumed run reads the intake it stored before; the given file must match it.
    stored = _store_intake(store, name, text, reuse_intake or resume is not None)
    config = get_config(store)
    language = config.document_language
    loose = config.evidence_match == "normalised"  # spec 73 section 4
    checklist = load_checklist(checklist_path(DocType.BRD))
    # Before the team opens: a broken index stops the stage with nothing written (Req. 9.8).
    session = knowledge(store)
    team, checkpoint = open_team(store, DocType.BRD, {f"intake/{name}": 1}, resume)
    team.keeps_blocking = keeps_blocking(checklist)
    attach_knowledge(team, session)
    writer = with_lessons(
        RecordingLLM(llm, team, role="writer"), store, DocType.BRD, "writer"
    )  # spec 69
    reviewer = RecordingLLM(qa_llm or llm, team, role="qa")
    style = StyleFeedback()

    draft = run_writer_review(
        team,
        write=lambda previous, feedback: write_brd(
            writer,
            stored,
            language,
            previous,
            feedback,
            BRD_DOC_ID,
            references=kb_block(session, "writer", stored),
        ),
        # The intake-citation rule stays; Chunk_Refs only add to it (Requirement 10.8).
        gate=lambda d: [
            *validate_draft(d, stored, language, loose=loose),
            *validate_sections(
                d.sections, DocType.BRD, language=language, line_count=len(intake_lines(stored))
            ),
            *style.feedback(team, lint_brd_draft(d, language)),
            *kb_gate(session, "writer", kb_citations(BRD_DOC_ID, d.requirements)),
        ],
        review=lambda d: review(
            reviewer,
            checklist=checklist,
            item_counts={BRD_DOC_ID: len(d.requirements)},
            upstream=number_lines(stored),
            draft_view=brd_draft_view(d, BRD_DOC_ID),
            language=language,
            references=kb_text(session, "writer"),
            reference_refs=kb_refs(session, "writer"),
        ),
        start=checkpoint_draft(checkpoint, "draft", BrdDraft),
        start_feedback=checkpoint_feedback(checkpoint, "writer"),
        writer_questions=lambda d: [
            QuestionDraft(
                refs=[citation(f"intake/{name}", q.start_line, q.end_line)],
                text=q.question,
            )
            for q in d.open_questions
        ],
    )
    if draft is None:
        return stage_result(team, team.finish(TeamRunStatus.ESCALATED))

    artifacts = assign_ids(
        draft,
        project_id=store.project_id,
        intake_ref=f"intake/{name}",
        first_req_number=next_requirement_number(list_requirements(store)),
    )
    for requirement in artifacts.requirements:
        add_requirement(store, requirement)
    store_document(store, artifacts.document, artifacts.content)
    for link in artifacts.links:
        add_trace_link(store, link)
    xlsx_path = render_to_project(store, BRD_DOC_ID, templates_root)
    run = team.finish(TeamRunStatus.DONE)
    return stage_result(
        team,
        run,
        document_id=BRD_DOC_ID,
        requirement_ids=tuple(r.id for r in artifacts.requirements),
        xlsx_path=xlsx_path,
        open_questions=tuple(
            f"L{q.start_line}-L{q.end_line}: {q.question}" for q in draft.open_questions
        ),
        uncovered_lines=tuple(uncovered_lines(draft, stored)),
    )
