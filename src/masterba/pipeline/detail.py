"""Detail Design stage: Basic Design -> designer/tester/QA team -> detail + UT (spec 06)."""

from dataclasses import dataclass
from pathlib import Path

from masterba.agents import checklist_path, load_checklist, review
from masterba.agents.depth import validate_depth
from masterba.agents.design_writer import active_srs_items, srs_view
from masterba.agents.detail_writer import (
    DetailDesignDraft,
    active_basic_items,
    basic_view,
    detail_view,
    tidy_detail_draft,
    validate_detail_draft,
    write_detail,
)
from masterba.agents.diagrams import item_kinds, to_diagrams, validate_diagrams
from masterba.agents.sections import (
    section_ref,
    to_content,
    upstream_sections_block,
    validate_sections,
)
from masterba.agents.unit_test_writer import (
    UnitTestDraft,
    tidy_unit_test_draft,
    unit_cases_view,
    validate_unit_test_draft,
    write_unit_tests,
)
from masterba.impl.readiness import Readiness
from masterba.impl.stack import STACKS_DIR
from masterba.knowledge import open_session
from masterba.lessons.prompt import with_lessons
from masterba.llm import LLM
from masterba.models import (
    BasicDesignContent,
    DetailDesignContent,
    DetailDesignItem,
    Document,
    SrsContent,
    TestCaseItem,
    TestExclusion,
    TestSpecContent,
    TraceLink,
)
from masterba.models.enums import DocType, Level, LinkType, ReviewStage, TeamRunStatus
from masterba.pipeline.basic import DESIGN_DOC_ID
from masterba.pipeline.design_reading import READER, gap_feedback, read_gaps, save_reading
from masterba.pipeline.srs import SRS_DOC_ID
from masterba.pipeline.stage import (
    KnowledgeOpener,
    LastSeen,
    Resume,
    StageResult,
    attach_knowledge,
    checkpoint_draft,
    checkpoint_feedback,
    document_exists,
    kb_block,
    kb_citations,
    kb_gate,
    kb_refs,
    kb_text,
    keeps_blocking,
    latest_version,
    make_document,
    open_team,
    stage_result,
    store_document,
    tidied,
    tidied_design,
    unique_links,
)
from masterba.rendering import render_to_project
from masterba.review import check_stage_start
from masterba.team import (
    Answer,
    DesignTestHooks,
    DesignTestResult,
    DesignTestStart,
    Question,
    RecordingLLM,
    Team,
    run_design_test_team,
)
from masterba.team.models import MessageType
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    add_trace_link,
    get_config,
    get_document,
)

DETAIL_DOC_ID = "DOC-DETAIL_DESIGN-0001"
UT_DOC_ID = "DOC-TEST_UT-0001"


@dataclass(frozen=True)
class DetailArtifacts:
    documents: tuple[tuple[Document, DetailDesignContent | TestSpecContent], ...]
    links: tuple[TraceLink, ...]


def assign_detail_ids(
    result: DesignTestResult[DetailDesignDraft, UnitTestDraft], *, project_id: str
) -> DetailArtifacts:
    """Pure id assignment: items by position, `TC-UT-####` in draft order."""
    detail, tests = result.design, result.tests
    items: list[DetailDesignItem] = []
    links: list[TraceLink] = []
    for number, item in enumerate(detail.items, start=1):
        ref = f"{DETAIL_DOC_ID}#item.{number}"
        refines = list(dict.fromkeys(item.refines))
        items.append(
            DetailDesignItem(
                item_id=ref,
                kind=item.kind,
                name=item.name,
                spec=item.spec,
                refines=refines,
                facets=item.facets,
                data_fields=item.data_fields,
                kb_citations=item.kb_citations,
            )
        )
        links.extend(
            TraceLink(from_id=basic_ref, to_id=ref, link_type=LinkType.REALIZES)
            for basic_ref in refines
        )
    cases: list[TestCaseItem] = []
    for number, case in enumerate(tests.ut_cases, start=1):
        test_id = f"TC-UT-{number:04d}"
        targets = list(dict.fromkeys(case.verifies))
        cases.append(
            TestCaseItem(
                item_id=f"{UT_DOC_ID}#item.{number}",
                test_id=test_id,
                level=Level.UT,
                precondition=case.precondition,
                input=case.input,
                steps=case.steps,
                expected=case.expected,
                verifies=targets,
                kb_citations=case.kb_citations,
            )
        )
        links.extend(
            TraceLink(from_id=target, to_id=test_id, link_type=LinkType.TESTS) for target in targets
        )
    exclusions = [TestExclusion(item_ref=e.item_ref, reason=e.reason) for e in tests.exclusions]
    documents: tuple[tuple[Document, DetailDesignContent | TestSpecContent], ...] = (
        (
            make_document(DETAIL_DOC_ID, DocType.DETAIL_DESIGN, project_id),
            DetailDesignContent(
                items=items,
                sections=to_content(detail.sections),
                diagrams=to_diagrams(detail.diagrams),
            ),
        ),
        (
            make_document(UT_DOC_ID, DocType.TEST_UT, project_id),
            TestSpecContent(items=cases, exclusions=exclusions),
        ),
    )
    return DetailArtifacts(documents, tuple(unique_links(links)))


Reading = tuple[Readiness | None, str]


def _read(
    store: ProjectStore,
    team: Team,
    outcome: DesignTestResult[DetailDesignDraft, UnitTestDraft],
    basic: BasicDesignContent,
    reader: LLM,
    stacks_dir: Path,
) -> Reading:
    artifacts = assign_detail_ids(outcome, project_id=store.project_id)
    (_, detail), (_, tests) = artifacts.documents
    assert isinstance(detail, DetailDesignContent) and isinstance(tests, TestSpecContent)
    return read_gaps(
        store,
        team,
        reader,
        basic=basic,
        detail=detail,
        unit_cases=tests.items,
        stacks_dir=stacks_dir,
    )


def _read_and_revise(
    store: ProjectStore,
    team: Team,
    hooks: DesignTestHooks[DetailDesignDraft, UnitTestDraft],
    outcome: DesignTestResult[DetailDesignDraft, UnitTestDraft],
    basic: BasicDesignContent,
    reader: LLM,
    stacks_dir: Path,
) -> tuple[DesignTestResult[DetailDesignDraft, UnitTestDraft] | None, Reading]:
    """Read the draft for gaps; with gaps, one more cycle of the writers, then read again.

    The cycle runs only when a round and tokens are left, so the reading never makes the stage
    escalate on its own (spec 63 section 3.2).
    """
    reading = _read(store, team, outcome, basic, reader, stacks_dir)
    found = reading[0]
    if found is None or not found.gaps:
        return outcome, reading
    if team.rounds >= team.max_rounds or team.budget_exhausted():
        team.post(READER, "team", MessageType.FEEDBACK, None, "no round left to settle the gaps")
        return outcome, reading
    lines = tuple(gap_feedback(g) for g in found.gaps)
    for line in lines:
        team.post(READER, "designer", MessageType.FEEDBACK, None, line[:2000])
    start = DesignTestStart(outcome.design, outcome.tests, lines, lines, outcome.unresolved)
    revised = run_design_test_team(team, hooks, start)
    if revised is None:
        return None, reading
    return revised, _read(store, team, revised, basic, reader, stacks_dir)


def _srs_text(store: ProjectStore) -> str:
    """The active SRS items, or "" when the project has no SRS (spec 33 section 4)."""
    if not document_exists(store, SRS_DOC_ID):
        return ""
    _, srs = get_document(store, SRS_DOC_ID)
    return srs_view(active_srs_items(srs)) if isinstance(srs, SrsContent) else ""


def run_detail_design(
    store: ProjectStore,
    templates_root: Path,
    designer_llm: LLM,
    *,
    tester_llm: LLM | None = None,
    qa_llm: LLM | None = None,
    resume: Resume | None = None,
    knowledge: KnowledgeOpener = open_session,
    stacks_dir: Path = STACKS_DIR,
) -> StageResult:
    """Run the Detail Design stage as a three-member team; artifacts are written only when done."""
    check_stage_start(store, ReviewStage.DETAIL)  # before the team opens (spec 15 3.2)
    _, content = get_document(store, DESIGN_DOC_ID)
    assert isinstance(content, BasicDesignContent)
    basic_items = active_basic_items(content)
    if not basic_items:
        raise InvalidDocumentError("the Basic Design has no active items to detail")

    language = get_config(store).document_language
    part_size = get_config(store).draft_part_size  # spec 73 section 2
    design_checklist = load_checklist(checklist_path(DocType.DETAIL_DESIGN))
    tests_checklist = load_checklist(checklist_path("unit_tests"))
    session = knowledge(store)  # before the team opens (Requirement 9.8)
    team, checkpoint = open_team(
        store, DocType.DETAIL_DESIGN, {DESIGN_DOC_ID: latest_version(store, DESIGN_DOC_ID)}, resume
    )
    team.keeps_blocking = keeps_blocking(design_checklist, tests_checklist)
    attach_knowledge(team, session)
    # spec 69: the approved lessons of the stage, in the system prompt of each role
    designer = with_lessons(
        RecordingLLM(designer_llm, team, role="designer"), store, DocType.DETAIL_DESIGN, "designer"
    )
    tester = with_lessons(
        RecordingLLM(tester_llm or designer_llm, team, role="tester"),
        store,
        DocType.DETAIL_DESIGN,
        "tester",
    )
    reviewer = RecordingLLM(qa_llm or designer_llm, team, role="qa")
    basic_text = basic_view(basic_items)
    basic_sections = upstream_sections_block(DESIGN_DOC_ID, content.sections)
    srs_text = _srs_text(store)
    section_sources = {
        *(i.item_id for i in basic_items),
        *(section_ref(DESIGN_DOC_ID, s.key) for s in content.sections),
    }

    tests_seen: LastSeen[DetailDesignDraft] = LastSeen()
    hooks: DesignTestHooks[DetailDesignDraft, UnitTestDraft] = DesignTestHooks(
        write_design=lambda previous, feedback: write_detail(
            designer,
            basic_items,
            language,
            previous,
            feedback,
            DETAIL_DOC_ID,
            references=kb_block(session, "designer", basic_text),
            upstream_sections=basic_sections,
            srs=srs_text,
            patch=team.revision_mode == "patch",
            part_size=part_size,
        ),
        write_tests=lambda detail, previous, feedback: tests_seen.call(
            detail,
            lambda before: write_unit_tests(
                tester,
                detail,
                basic_items,
                language,
                previous,
                feedback,
                DETAIL_DOC_ID,
                UT_DOC_ID,
                references=kb_block(
                    session, "tester", f"{basic_text}\n{detail_view(detail, DETAIL_DOC_ID)}"
                ),
                patch=team.revision_mode == "patch",
                design_before=before,
            ),
        ),
        gate_design=lambda d: [
            *validate_detail_draft(d, basic_items, DETAIL_DOC_ID, language),
            *validate_sections(
                d.sections, DocType.DETAIL_DESIGN, language=language, known_sources=section_sources
            ),
            *validate_diagrams(
                d.diagrams,
                DocType.DETAIL_DESIGN,
                item_kinds(d, DETAIL_DOC_ID),
                language=language,
                screen_kind=None,
            ),
            *validate_depth(d.items),
            *kb_gate(session, "designer", kb_citations(DETAIL_DOC_ID, d.items)),
        ],
        gate_tests=lambda d, t: [
            *validate_unit_test_draft(t, d, DETAIL_DOC_ID, language),
            *kb_gate(session, "tester", kb_citations(UT_DOC_ID, t.ut_cases)),
        ],
        tidy_design=lambda d: tidied_design(
            tidy_detail_draft(
                d,
                lambda ss: validate_sections(
                    ss, DocType.DETAIL_DESIGN, language=language, known_sources=section_sources
                ),
                lambda dd: validate_diagrams(
                    dd,
                    DocType.DETAIL_DESIGN,
                    item_kinds(d, DETAIL_DOC_ID),
                    language=language,
                    screen_kind=None,
                ),
            )
        ),
        tidy_tests=lambda t: tidied(tidy_unit_test_draft(t), language),
        questions=lambda t: [Question(q.ref, q.question) for q in t.questions],
        answers=lambda d: [Answer(a.ref, a.text) for a in d.answers],
        review_design=lambda d: review(
            reviewer,
            checklist=design_checklist,
            item_counts={DETAIL_DOC_ID: len(d.items)},
            upstream="\n\n".join(
                filter(
                    None, (basic_text, basic_sections, srs_text and f"<srs>\n{srs_text}\n</srs>")
                )
            ),
            draft_view=team.review_view("design", detail_view(d, DETAIL_DOC_ID), "designer"),
            language=language,
            references=kb_text(session, "designer", basic_text),
            reference_refs=kb_refs(session, "designer", basic_text),
        ),
        review_tests=lambda d, t: review(
            reviewer,
            checklist=tests_checklist,
            item_counts={UT_DOC_ID: len(t.ut_cases)},
            upstream=basic_text,
            changing_upstream=(
                f"Detail Design:\n"
                f"{team.review_view('design-for-tests', detail_view(d, DETAIL_DOC_ID))}"
            ),
            draft_view=team.review_view("tests", unit_cases_view(t, UT_DOC_ID), "tester"),
            language=language,
            references=kb_text(session, "tester", f"{basic_text}\n{detail_view(d, DETAIL_DOC_ID)}"),
            reference_refs=kb_refs(
                session, "tester", f"{basic_text}\n{detail_view(d, DETAIL_DOC_ID)}"
            ),
        ),
    )
    start = (
        DesignTestStart(
            checkpoint_draft(checkpoint, "design", DetailDesignDraft),
            checkpoint_draft(checkpoint, "tests", UnitTestDraft),
            checkpoint_feedback(checkpoint, "designer"),
            checkpoint_feedback(checkpoint, "tester"),
            checkpoint_feedback(checkpoint, "unresolved"),
        )
        if checkpoint
        else None
    )
    outcome = run_design_test_team(team, hooks, start)
    if outcome is None:
        return stage_result(team, team.finish(TeamRunStatus.ESCALATED))
    reading: tuple[Readiness | None, str] | None = None
    if get_config(store).detail_readiness:  # spec 63 section 3
        outcome, reading = _read_and_revise(
            store, team, hooks, outcome, content, reviewer, stacks_dir
        )
        if outcome is None:
            return stage_result(team, team.finish(TeamRunStatus.ESCALATED))

    artifacts = assign_detail_ids(outcome, project_id=store.project_id)
    for document, doc_content in artifacts.documents:
        store_document(store, document, doc_content)
    for link in artifacts.links:
        add_trace_link(store, link)
    paths = [
        render_to_project(store, document.id, templates_root) for document, _ in artifacts.documents
    ]
    if reading is not None and reading[0] is not None:
        save_reading(store, team.run_id, reading[1], reading[0])
    run = team.finish(TeamRunStatus.DONE)
    return stage_result(
        team,
        run,
        document_ids=tuple(document.id for document, _ in artifacts.documents),
        xlsx_path=paths[0],
        open_questions=outcome.unresolved,
    )
