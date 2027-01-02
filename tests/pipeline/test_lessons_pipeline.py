"""Spec 69 section 4: approved lessons reach the writer's and the coder's system prompts."""

from pathlib import Path

from factories import draft_for, intake_path, login_srs_draft, qa_pass
from masterba.lessons.prompt import HEADING, work_tree
from masterba.lessons.store import Lesson, save_lessons
from masterba.llm import FakeLLM
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_brd, run_impl, run_srs
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, happy_models, happy_sandbox

TEMPLATES = Path(__file__).parents[2] / "templates"
LOGIN = "login_system.txt"


def approved(stage: str, role: str, text: str) -> Lesson:
    return Lesson(
        id="L-0001",
        key="qa: SRS-02",
        source="qa",
        stage=stage,
        role=role,
        text=text,
        status="approved",
        created="2027-01-02",
    )


def test_an_srs_lesson_reaches_the_writer_and_not_qa(store: ProjectStore) -> None:
    run_brd(store, TEMPLATES, FakeLLM([draft_for(LOGIN), qa_pass()]), intake_path(LOGIN))
    save_lessons(work_tree(store), [approved("SRS", "writer", "Give every statement a hint.")])
    fake = FakeLLM([login_srs_draft(), qa_pass()])
    result = run_srs(store, TEMPLATES, fake)
    assert result.status is TeamRunStatus.DONE
    writer, qa = fake.calls
    assert HEADING in writer.system
    assert "- Give every statement a hint." in writer.system
    assert HEADING not in qa.system
    transcripts = list((store.path / "runs").glob("RUN-*/transcripts/*request.txt"))
    assert any("- Give every statement a hint." in p.read_text("utf-8") for p in transcripts)


def test_a_project_may_turn_lessons_off(store: ProjectStore) -> None:
    set_config(store, get_config(store).model_copy(update={"lessons": False}))
    run_brd(store, TEMPLATES, FakeLLM([draft_for(LOGIN), qa_pass()]), intake_path(LOGIN))
    save_lessons(work_tree(store), [approved("SRS", "writer", "Give every statement a hint.")])
    fake = FakeLLM([login_srs_draft(), qa_pass()])
    run_srs(store, TEMPLATES, fake)
    assert all(HEADING not in c.system for c in fake.calls)


def test_a_code_lesson_reaches_the_coder(chain: ProjectStore) -> None:
    save_lessons(work_tree(chain), [approved("CODE", "coder", "Call the API through ApiClient.")])
    models = happy_models()
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    coder = models.fakes["std"].calls[0]
    assert "- Call the API through ApiClient." in coder.system
    assert "- Call the API through ApiClient." in models.fakes["light"].calls[0].system
