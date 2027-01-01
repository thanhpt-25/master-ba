"""Spec 55: limits per slice and for the system step, read again while the run runs; a stop
on request at the next safe point."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from masterba.cli import build_parser
from masterba.cli_sandbox import stop_cli
from masterba.impl.budget import request_stop, stop_requested
from masterba.impl.stops import stop_reason
from masterba.llm import FakeLLM, LLMResult
from masterba.llm.base import T
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.pipeline.impl import run_impl_autonomously
from masterba.trace_store import ProjectStore, get_config, set_config
from masterba.trace_store.store import write_config
from pipeline.test_impl_pipeline import NEST, Models, happy_models, happy_sandbox


@dataclass
class Acting(FakeLLM):
    """A scripted model that does something once, on its first call (a person meanwhile)."""

    act: Callable[[], object] = lambda: None
    on: int = 1  # the call after which it acts

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        result = super().generate(system=system, user=user, output=output, tool_name=tool_name)
        if len(self.calls) == self.on:
            self.act()
        return result


def limits(store: ProjectStore, **values: Any) -> None:
    set_config(store, get_config(store).model_copy(update=values))


def acting(models: Models, name: str, act: Callable[[], object], on: int = 1) -> Models:
    models.fakes[name] = Acting(list(models.fakes[name].responses), act=act, on=on)
    return models


def transcripts(store: ProjectStore, run_id: str, name: str) -> list[str]:
    folder = store.path / "runs" / run_id / "transcripts"
    return [p.read_text(encoding="utf-8") for p in sorted(folder.glob(f"*-{name}.txt"))]


def test_a_slice_stops_before_the_call_that_would_pass_its_limit(chain: ProjectStore) -> None:
    limits(chain, impl_slice_token_limit=250)
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.done == ()
    assert result.escalations[0].startswith("SL-01: token budget of the slice would be exceeded")
    assert result.escalations[0].endswith("> 250, impl_slice_token_limit)")
    assert stop_reason(result.escalations) == "budget"
    # the run budget is far away: the slice limit stopped it
    assert result.tokens_used < get_config(chain).impl_token_budget  # type: ignore[operator]


def test_a_limit_raised_while_the_run_runs_lets_it_go_on(chain: ProjectStore) -> None:
    limits(chain, impl_slice_token_limit=250)

    def raise_it() -> None:  # the person edits project.json; no stop, no resume
        write_config(chain, get_config(chain).model_copy(update={"impl_slice_token_limit": 5000}))

    models = acting(happy_models(), "std", raise_it)
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert transcripts(chain, result.run_id, "token-limits") == [
        "impl_slice_token_limit 250 -> 5000\n"
    ]


def test_a_run_budget_raised_while_the_run_runs_is_taken(chain: ProjectStore) -> None:
    limits(chain, impl_token_budget=1200)

    def raise_it() -> None:
        write_config(chain, get_config(chain).model_copy(update={"impl_token_budget": 50_000}))

    models = acting(happy_models(), "std", raise_it)
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.tokens_used > 1200


def test_the_average_of_the_last_slices_stops_before_the_next_one(chain: ProjectStore) -> None:
    limits(chain, impl_slice_average_limit=100, impl_slice_average_window=2)
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.done == ("SL-01", "SL-02")
    assert result.escalations[0].startswith("token budget: the last 2 slices (SL-01, SL-02) cost ")
    assert stop_reason(result.escalations) == "budget"


def test_the_average_is_not_checked_after_the_last_slice(chain: ProjectStore) -> None:
    limits(chain, impl_slice_average_limit=100, impl_slice_average_window=3)
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations


def test_the_system_step_stops_on_its_own_limit(chain: ProjectStore) -> None:
    limits(chain, impl_system_token_limit=1)
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.done == ("SL-01", "SL-02", "SL-03")
    assert result.escalations[0].startswith("system: token budget of the system step")
    assert stop_reason(result.escalations) == "budget"


def test_a_stop_request_stops_the_run_before_the_next_slice(chain: ProjectStore) -> None:
    models = acting(happy_models(), "std", lambda: request_stop(chain))
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.done == ("SL-01",)  # the slice being built is finished, not cut
    assert result.escalations == ("stopped on request before SL-02",)
    assert stop_reason(result.escalations) == "requested"
    assert not stop_requested(chain)  # taken once


def test_a_stop_request_in_the_system_step_stops_before_its_review(chain: ProjectStore) -> None:
    # the light model writes the tests of the three slices, then the ST tests
    models = acting(happy_models(), "light", lambda: request_stop(chain), on=4)
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.done == ("SL-01", "SL-02", "SL-03")
    assert result.escalations[0].startswith(
        "stopped on request in the system step, before its review"
    )
    assert stop_reason(result.escalations) == "requested"


def test_a_request_from_before_the_run_does_not_stop_it(chain: ProjectStore) -> None:
    request_stop(chain)
    result = run_impl_autonomously(
        chain, happy_models().picker(), happy_sandbox(), lambda _dr: False, stack=NEST
    )
    assert result.status is TeamRunStatus.DONE, result.escalations


def test_masterba_run_stop_writes_and_cancels_the_request(chain: ProjectStore, capsys: Any) -> None:
    parser = build_parser()
    assert stop_cli(parser.parse_args(["run", "stop", "--project", "PRJ-001"]), chain) == 0
    assert stop_requested(chain)
    cancel = parser.parse_args(["run", "stop", "--project", "PRJ-001", "--cancel"])
    assert stop_cli(cancel, chain) == 0
    assert not stop_requested(chain)
    out = capsys.readouterr().out
    assert '"stop": "requested"' in out and '"stop": "cancelled"' in out
