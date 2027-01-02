"""Basic Design stage: SRS -> designer/tester/QA team -> design + IT + ST (spec 05)."""

from dataclasses import dataclass
from pathlib import Path

from masterba.agents import checklist_path, load_checklist, review
from masterba.agents.depth import validate_depth
from masterba.agents.design_writer import (
    BasicDesignDraft,
    active_srs_items,
    brd_view,
    design_view,
    srs_view,
    tidy_design_draft,
    validate_design_draft,
    write_design,
)
from masterba.agents.diagrams import item_kinds, to_diagrams, validate_diagrams
from masterba.agents.sections import (
    section_ref,
    to_content,
    upstream_sections_block,
    validate_sections,
)
from masterba.agents.test_writer import (
    TestDraft,
    cases_view,
    tidy_test_draft,
    validate_test_draft,
    write_tests,
)
from masterba.knowledge import open_session
from masterba.lessons.prompt import with_lessons
from masterba.llm import LLM
from masterba.models import (
    BasicDesignContent,
    BasicDesignItem,
    BrdContent,
    Document,
    SrsContent,
    TestCaseItem,
    TestExclusion,
    TestSpecContent,
    TraceLink,
)
from masterba.models.enums import DocType, Level, LinkType, ReviewStage, TeamRunStatus
from masterba.pipeline.brd import BRD_DOC_ID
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
    run_design_test_team,
)
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    add_trace_link,
    get_config,
    get_document,
)

DESIGN_DOC_ID = "DOC-BASIC_DESIGN-0001"
IT_DOC_ID = "DOC-TEST_IT-0001"
ST_DOC_ID = "DOC-TEST_ST-0001"


@dataclass(frozen=True)
class BasicArtifacts:
    documents: tuple[tuple[Document, BasicDesignContent | TestSpecContent], ...]
    links: tuple[TraceLink, ...]


def assign_basic_ids(
    result: DesignTestResult[BasicDesignDraft, TestDraft], *, project_id: str
) -> BasicArtifacts:
    """Pure id assignment: items by position, test ids in draft order."""
    design, tests = result.design, result.tests
    design_items: list[BasicDesignItem] = []
    links: list[TraceLink] = []
    for number, item in enumerate(design.items, start=1):
        ref = f"{DESIGN_DOC_ID}#item.{number}"
        design_items.append(
            BasicDesignItem(
                item_id=ref,
                kind=item.kind,
                name=item.name,
                description=item.description,
                realizes=list(dict.fromkeys(item.realizes)),
                facets=item.facets,
                data_fields=item.data_fields,
                kb_citations=item.kb_citations,
            )
        )
        links.extend(
            TraceLink(from_id=srs_ref, to_id=ref, link_type=LinkType.REALIZES)
            for srs_ref in dict.fromkeys(item.realizes)
        )
    design_prefix = f"{DESIGN_DOC_ID}#"
    contents: dict[Level, TestSpecContent] = {}
    for level, doc_id, cases in (
        (Level.IT, IT_DOC_ID, tests.it_cases),
        (Level.ST, ST_DOC_ID, tests.st_cases),
    ):
        items: list[TestCaseItem] = []
        for number, case in enumerate(cases, start=1):
            test_id = f"TC-{level.value}-{number:04d}"
            targets = list(dict.fromkeys(case.verifies))
            items.append(
                TestCaseItem(
                    item_id=f"{doc_id}#item.{number}",
                    test_id=test_id,
                    level=level,
                    precondition=case.precondition,
                    input=case.input,
                    steps=case.steps,
                    expected=case.expected,
                    verifies=targets,
                    kb_citations=case.kb_citations,
                )
            )
            links.extend(
                TraceLink(from_id=target, to_id=test_id, link_type=LinkType.TESTS)
                for target in targets
            )
        wanted_design = level is Level.IT
        exclusions = [
            TestExclusion(item_ref=e.item_ref, reason=e.reason)
            for e in tests.exclusions
            if e.item_ref.startswith(design_prefix) == wanted_design
        ]
        contents[level] = TestSpecContent(items=items, exclusions=exclusions)
    documents: tuple[tuple[Document, BasicDesignContent | TestSpecContent], ...] = (
        (
            make_document(DESIGN_DOC_ID, DocType.BASIC_DESIGN, project_id),
            BasicDesignContent(
                items=design_items,
                sections=to_content(design.sections),
                diagrams=to_diagrams(design.diagrams),
            ),
        ),
        (make_document(IT_DOC_ID, DocType.TEST_IT, project_id), contents[Level.IT]),
        (make_document(ST_DOC_ID, DocType.TEST_ST, project_id), contents[Level.ST]),
    )
    return BasicArtifacts(documents, tuple(unique_links(links)))


def _brd_text(store: ProjectStore) -> str:
    """The BRD's in-scope requirements, or "" when the project has no BRD (spec 33 section 4)."""
    if not document_exists(store, BRD_DOC_ID):
        return ""
    _, brd = get_document(store, BRD_DOC_ID)
    return brd_view(brd) if isinstance(brd, BrdContent) else ""


def run_basic_design(
    store: ProjectStore,
    templates_root: Path,
    designer_llm: LLM,
    *,
    tester_llm: LLM | None = None,
    qa_llm: LLM | None = None,
    resume: Resume | None = None,
    knowledge: KnowledgeOpener = open_session,
) -> StageResult:
    """Run the Basic Design stage as a three-member team; artifacts are written only when done."""
    check_stage_start(store, ReviewStage.BASIC)  # before the team opens (spec 15 3.2)
    _, content = get_document(store, SRS_DOC_ID)
    assert isinstance(content, SrsContent)
    srs_items = active_srs_items(content)
    if not srs_items:
        raise InvalidDocumentError("the SRS has no active items to design from")

    language = get_config(store).document_language
    part_size = get_config(store).draft_part_size  # spec 73 section 2
    design_checklist = load_checklist(checklist_path(DocType.BASIC_DESIGN))
    tests_checklist = load_checklist(checklist_path("tests"))
    session = knowledge(store)  # before the team opens (Requirement 9.8)
    team, checkpoint = open_team(
        store, DocType.BASIC_DESIGN, {SRS_DOC_ID: latest_version(store, SRS_DOC_ID)}, resume
    )
    team.keeps_blocking = keeps_blocking(design_checklist, tests_checklist)
    attach_knowledge(team, session)
    # spec 69: the approved lessons of the stage, in the system prompt of each role
    designer = with_lessons(
        RecordingLLM(designer_llm, team, role="designer"), store, DocType.BASIC_DESIGN, "designer"
    )
    tester = with_lessons(
        RecordingLLM(tester_llm or designer_llm, team, role="tester"),
        store,
        DocType.BASIC_DESIGN,
        "tester",
    )
    reviewer = RecordingLLM(qa_llm or designer_llm, team, role="qa")
    srs_text = srs_view(srs_items)
    srs_sections = upstream_sections_block(SRS_DOC_ID, content.sections)
    brd_text = _brd_text(store)
    section_sources = {
        *(i.item_id for i in srs_items),
        *(section_ref(SRS_DOC_ID, s.key) for s in content.sections),
    }

    tests_seen: LastSeen[BasicDesignDraft] = LastSeen()
    hooks: DesignTestHooks[BasicDesignDraft, TestDraft] = DesignTestHooks(
        write_design=lambda previous, feedback: write_design(
            designer,
            srs_items,
            language,
            previous,
            feedback,
            DESIGN_DOC_ID,
            references=kb_block(session, "designer", srs_text),
            upstream_sections=srs_sections,
            brd=brd_text,
            patch=team.revision_mode == "patch",
            part_size=part_size,
        ),
        write_tests=lambda design, previous, feedback: tests_seen.call(
            design,
            lambda before: write_tests(
                tester,
                design,
                srs_items,
                language,
                previous,
                feedback,
                DESIGN_DOC_ID,
                IT_DOC_ID,
                ST_DOC_ID,
                references=kb_block(
                    session, "tester", f"{srs_text}\n{design_view(design, DESIGN_DOC_ID)}"
                ),
                patch=team.revision_mode == "patch",
                design_before=before,
            ),
        ),
        gate_design=lambda d: [
            *validate_design_draft(d, srs_items, DESIGN_DOC_ID, language),
            *validate_sections(
                d.sections, DocType.BASIC_DESIGN, language=language, known_sources=section_sources
            ),
            *validate_diagrams(
                d.diagrams,
                DocType.BASIC_DESIGN,
                item_kinds(d, DESIGN_DOC_ID),
                language=language,
                screen_kind="screen",
            ),
            *validate_depth(d.items),
            *kb_gate(session, "designer", kb_citations(DESIGN_DOC_ID, d.items)),
        ],
        gate_tests=lambda d, t: [
            *validate_test_draft(t, d, srs_items, DESIGN_DOC_ID, language),
            *kb_gate(
                session,
                "tester",
                [*kb_citations(IT_DOC_ID, t.it_cases), *kb_citations(ST_DOC_ID, t.st_cases)],
            ),
        ],
        tidy_design=lambda d: tidied_design(
            tidy_design_draft(
                d,
                lambda ss: validate_sections(
                    ss, DocType.BASIC_DESIGN, language=language, known_sources=section_sources
                ),
                lambda dd: validate_diagrams(
                    dd,
                    DocType.BASIC_DESIGN,
                    item_kinds(d, DESIGN_DOC_ID),
                    language=language,
                    screen_kind="screen",
                ),
            )
        ),
        tidy_tests=lambda t: tidied(tidy_test_draft(t), language),
        questions=lambda t: [Question(q.ref, q.question) for q in t.questions],
        answers=lambda d: [Answer(a.ref, a.text) for a in d.answers],
        review_design=lambda d: review(
            reviewer,
            checklist=design_checklist,
            item_counts={DESIGN_DOC_ID: len(d.items)},
            upstream="\n\n".join(
                filter(None, (srs_text, srs_sections, brd_text and f"<brd>\n{brd_text}\n</brd>"))
            ),
            draft_view=team.review_view("design", design_view(d, DESIGN_DOC_ID), "designer"),
            language=language,
            references=kb_text(session, "designer", srs_text),
            reference_refs=kb_refs(session, "designer", srs_text),
        ),
        review_tests=lambda d, t: review(
            reviewer,
            checklist=tests_checklist,
            item_counts={IT_DOC_ID: len(t.it_cases), ST_DOC_ID: len(t.st_cases)},
            upstream=srs_text,
            changing_upstream=(
                f"Basic Design:\n"
                f"{team.review_view('design-for-tests', design_view(d, DESIGN_DOC_ID))}"
            ),
            draft_view=team.review_view("tests", cases_view(t, IT_DOC_ID, ST_DOC_ID), "tester"),
            language=language,
            references=kb_text(session, "tester", f"{srs_text}\n{design_view(d, DESIGN_DOC_ID)}"),
            reference_refs=kb_refs(
                session, "tester", f"{srs_text}\n{design_view(d, DESIGN_DOC_ID)}"
            ),
        ),
    )
    start = (
        DesignTestStart(
            checkpoint_draft(checkpoint, "design", BasicDesignDraft),
            checkpoint_draft(checkpoint, "tests", TestDraft),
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

    artifacts = assign_basic_ids(outcome, project_id=store.project_id)
    for document, doc_content in artifacts.documents:
        store_document(store, document, doc_content)
    for link in artifacts.links:
        add_trace_link(store, link)
    paths = [
        render_to_project(store, document.id, templates_root) for document, _ in artifacts.documents
    ]
    run = team.finish(TeamRunStatus.DONE)
    return stage_result(
        team,
        run,
        document_ids=tuple(document.id for document, _ in artifacts.documents),
        xlsx_path=paths[0],
        open_questions=outcome.unresolved,
    )
