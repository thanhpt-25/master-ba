"""The design is read for gaps at the end of the Detail Design stage (spec 63 section 3)."""

import json
from typing import Any

import pytest

from factories import login_detail_draft, login_unit_draft, qa_pass
from implhelpers import Reader
from masterba.agents import QaReport
from masterba.impl.readiness import READINESS_TOOL, Readiness, ReadinessGap, ReadinessReview
from masterba.impl.sandbox import FakeSandbox
from masterba.impl.stack import STACKS_DIR
from masterba.llm import FakeLLM, LLMOutputError
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import DETAIL_DOC_ID, StageResult, run_detail_design, run_impl
from masterba.pipeline.design_reading import (
    NO_STACK,
    READING_FILE,
    chosen_stack,
    reading_key,
    save_reading,
    stack_conventions,
    stored_reading,
)
from masterba.pipeline.impl import design_lines, full_decisions, load_inputs
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_detail_pipeline import TEMPLATES, build_basic
from pipeline.test_impl_pipeline import NEST, Models

GAP = ReadinessGap(
    check="first_account",
    text="No one creates the first administrator account.",
    items=[f"{DETAIL_DOC_ID}#item.1"],
)
NO_GAP = ReadinessReview(gaps=[])


@pytest.fixture
def with_basic(store: ProjectStore) -> ProjectStore:
    return build_basic(store)


def turn_on(store: ProjectStore, **more: object) -> None:
    update = {"detail_readiness": True, **more}
    set_config(store, get_config(store).model_copy(update=update))


def detail(
    store: ProjectStore, designs: int, tests: int, reports: list[QaReport | ReadinessReview]
) -> tuple[StageResult, FakeLLM, FakeLLM, FakeLLM]:
    designer = FakeLLM([login_detail_draft()] * designs)
    tester = FakeLLM([login_unit_draft()] * tests)
    qa = FakeLLM(reports)
    result = run_detail_design(store, TEMPLATES, designer, tester_llm=tester, qa_llm=qa)
    return result, designer, tester, qa


def kept(store: ProjectStore) -> dict[str, Any]:
    data = json.loads((store.path / READING_FILE).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_stage_reads_nothing_by_default(with_basic: ProjectStore) -> None:
    result, _, _, qa = detail(with_basic, 1, 1, [qa_pass(), qa_pass()])
    assert result.status is TeamRunStatus.DONE and len(qa.calls) == 2
    assert not (with_basic.path / READING_FILE).exists()


def test_a_reading_with_no_gap_is_kept_with_the_key_of_the_implementation_run(
    with_basic: ProjectStore,
) -> None:
    turn_on(with_basic)
    result, designer, _, qa = detail(with_basic, 1, 1, [qa_pass(), qa_pass(), NO_GAP])

    assert result.status is TeamRunStatus.DONE and len(designer.calls) == 1
    assert qa.calls[-1].tool_name == READINESS_TOOL
    assert NO_STACK in qa.calls[-1].user  # no stack chosen yet
    assert f"{DETAIL_DOC_ID}#item.1" in qa.calls[-1].user  # the ids the draft is stored with
    data = kept(with_basic)
    assert data["run_id"] == result.run_id
    # The stored documents give the same key as the draft did.
    inputs = load_inputs(with_basic)
    key = reading_key(
        "\n".join(design_lines(inputs).values()),
        inputs.cases,
        stack_conventions(with_basic, STACKS_DIR, None),
        full_decisions(with_basic),
    )
    assert data["key"] == key
    assert stored_reading(with_basic, key) == (Readiness(gaps=[]), result.run_id)
    assert stored_reading(with_basic, "another key") is None


def test_gaps_go_back_to_the_writers_once_and_the_second_reading_is_kept(
    with_basic: ProjectStore,
) -> None:
    turn_on(with_basic)
    reports: list[QaReport | ReadinessReview] = [
        qa_pass(),
        qa_pass(),
        ReadinessReview(gaps=[GAP]),
        qa_pass(),
        qa_pass(),
        NO_GAP,
    ]
    result, designer, tester, qa = detail(with_basic, 2, 2, reports)

    assert result.status is TeamRunStatus.DONE and len(qa.calls) == 6
    assert len(designer.calls) == 2 and len(tester.calls) == 2
    for call in (designer.calls[1], tester.calls[1]):
        assert "Design readiness: first account of a role" in call.user
    assert kept(with_basic)["readiness"] == Readiness(gaps=[]).model_dump(mode="json")


def test_with_no_round_left_the_gaps_are_kept_for_the_implementation_run(
    with_basic: ProjectStore,
) -> None:
    turn_on(with_basic, team_max_rounds=1)
    result, designer, _, qa = detail(
        with_basic, 1, 1, [qa_pass(), qa_pass(), ReadinessReview(gaps=[GAP])]
    )
    assert result.status is TeamRunStatus.DONE and len(designer.calls) == 1
    assert kept(with_basic)["readiness"]["gaps"] == [GAP.model_dump(mode="json")]


def test_gaps_on_unknown_items_go_back_to_the_reader_and_are_dropped(
    with_basic: ProjectStore,
) -> None:
    turn_on(with_basic)
    unknown = ReadinessReview(gaps=[GAP.model_copy(update={"items": ["DOC-X-0001#item.9"]})])
    result, designer, _, qa = detail(
        with_basic, 1, 1, [qa_pass(), qa_pass(), unknown, unknown, unknown]
    )
    assert result.status is TeamRunStatus.DONE and len(designer.calls) == 1
    assert "failed these checks" in qa.calls[-1].user
    assert kept(with_basic)["readiness"]["gaps"] == []


def _impl_key(chain: ProjectStore) -> str:
    inputs = load_inputs(chain)
    return reading_key(
        "\n".join(design_lines(inputs).values()),
        inputs.cases,
        stack_conventions(chain, STACKS_DIR, NEST.profile),
        full_decisions(chain),
    )


def test_the_implementation_run_takes_a_reading_whose_key_matches(chain: ProjectStore) -> None:
    save_reading(chain, "RUN-0003", _impl_key(chain), Readiness(gaps=[GAP]))
    models = Models([], [], [])
    models.fakes["reader"] = Reader()
    result = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED and result.gaps == (GAP,)
    assert models.fakes["reader"].calls == []


def test_the_implementation_run_reads_again_when_anything_differs(chain: ProjectStore) -> None:
    save_reading(chain, "RUN-0003", "the key of another design", Readiness(gaps=[]))
    models = Models([], [], [])
    models.fakes["reader"] = Reader(ReadinessReview(gaps=[GAP]))
    result = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert result.gaps == (GAP,) and len(models.fakes["reader"].calls) == 1


def test_an_unreadable_answer_three_times_is_a_note_and_the_stage_goes_on(
    with_basic: ProjectStore,
) -> None:
    turn_on(with_basic)
    bad = LLMOutputError("no tool call", 10, 5)
    designer = FakeLLM([login_detail_draft()])
    tester = FakeLLM([login_unit_draft()])
    qa = FakeLLM([qa_pass(), qa_pass(), bad, bad, bad])
    result = run_detail_design(with_basic, TEMPLATES, designer, tester_llm=tester, qa_llm=qa)
    assert result.status is TeamRunStatus.DONE
    assert "call the tool with the full structure" in qa.calls[-1].user
    assert not (with_basic.path / READING_FILE).exists()
    mailbox = (with_basic.path / "runs" / result.run_id / "mailbox.json").read_text("utf-8")
    assert "design readiness: no usable answer" in mailbox


def test_the_chosen_stack_gives_its_conventions(store: ProjectStore) -> None:
    assert chosen_stack(store) is None
    path = store.path / "code" / "stack.json"
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    assert chosen_stack(store) is None
    path.write_text(json.dumps({"profile": NEST.profile}), encoding="utf-8")
    assert chosen_stack(store) == NEST.profile
    text = stack_conventions(store, STACKS_DIR, chosen_stack(store))
    assert NO_STACK not in text and "nestjs-react" in text
    assert text.endswith(f"The time zone of this project is {get_config(store).time_zone}.\n")


def test_a_damaged_reading_is_no_reading(store: ProjectStore) -> None:
    (store.path / READING_FILE).write_text("{", encoding="utf-8")
    assert stored_reading(store, "any") is None
