import shutil
from pathlib import Path

import pytest

from implhelpers import ENV
from masterba.cli import build_parser
from masterba.cli_sandbox import run_impl_cli
from masterba.impl.tiers import ModelPicker
from masterba.llm import FakeLLM
from masterba.llm.replay import ReplayLLM, ReplayStop, read_record
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, happy_models, happy_sandbox


def _copy(source: Path, target: Path) -> ProjectStore:
    shutil.copytree(source, target)
    return ProjectStore(target / "projects", "PRJ-001")


@pytest.fixture
def recorded(chain_source: Path, tmp_path: Path) -> Path:
    """The transcripts of a fake run that reached done."""
    store = _copy(chain_source, tmp_path / "paid")
    result = run_impl(store, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    return store.path / "runs" / result.run_id / "transcripts"


def test_a_replayed_run_answers_every_call_from_the_record(
    recorded: Path, chain_source: Path, tmp_path: Path
) -> None:
    store = _copy(chain_source, tmp_path / "copy")
    replay = ReplayLLM(read_record(recorded), source=str(recorded))
    result = run_impl(store, ModelPicker(replay.factory, ENV), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    report = replay.report()
    assert (report["ended"], report["records_left"], report["difference"]) == ("finished", 0, None)
    assert report["answered"] == len(read_record(recorded)) > 10
    assert report["chars_now"] == report["chars_recorded"]
    assert all(not c["dropped"] and not c["added"] for c in report["calls"])
    assert set(result.tokens_by_model.values()) == {0}  # no model was paid


def test_a_record_that_ends_early_stops_the_run_like_ctrl_c(
    recorded: Path, chain_source: Path, tmp_path: Path
) -> None:
    store = _copy(chain_source, tmp_path / "copy")
    calls = read_record(recorded)
    replay = ReplayLLM(calls[:-3])
    with pytest.raises(ReplayStop, match="past the end of the record"):
        run_impl(store, ModelPicker(replay.factory, ENV), happy_sandbox(), stack=NEST)
    assert replay.difference is not None
    assert replay.difference["call"] == len(calls) - 2
    checkpoints = sorted((store.path / "runs").glob("RUN-*/checkpoint*"))
    assert checkpoints, "the stopped run keeps what it has done"


def test_replay_needs_a_resume_and_a_record_of_another_copy(
    recorded: Path, chain_source: Path, tmp_path: Path
) -> None:
    store = _copy(chain_source, tmp_path / "copy")
    alone = build_parser().parse_args(
        ["run", "impl", "--project", "PRJ-001", "--replay", str(recorded)]
    )
    with pytest.raises(ValueError, match="--replay needs --resume"):
        run_impl_cli(alone, store, lambda _: FakeLLM([]))
    own = store.path / "runs" / "RUN-0001" / "transcripts"
    own.mkdir(parents=True, exist_ok=True)
    same = build_parser().parse_args(
        ["run", "impl", "--project", "PRJ-001", "--resume", "RUN-0001", "--replay", str(own)]
    )
    with pytest.raises(ValueError, match="own transcripts"):
        run_impl_cli(same, store, lambda _: FakeLLM([]))
    missing = build_parser().parse_args(
        ["run", "impl", "--project", "PRJ-001", "--resume", "RUN-0001", "--replay", "nowhere"]
    )
    with pytest.raises(ValueError, match="not a folder"):
        run_impl_cli(missing, store, lambda _: FakeLLM([]))
