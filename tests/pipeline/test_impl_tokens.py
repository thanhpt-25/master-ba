"""Spec 56: tokens by kind and by model, and what a run cost by the work tree's prices."""

import io
import json
from dataclasses import dataclass, replace

import pytest
from openpyxl import load_workbook

from masterba.impl.report import get_report
from masterba.llm import FakeLLM, LLMResult
from masterba.llm.base import T
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.pipeline.impl import impl_summary
from masterba.rendering.code_report import code_report_bytes
from masterba.team.workspace import PROGRESS
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, happy_models, happy_sandbox


@dataclass
class Cached(FakeLLM):
    """A scripted model whose every answer read 40 of its 100 input tokens from the cache."""

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        result = super().generate(system=system, user=user, output=output, tool_name=tool_name)
        return replace(result, cached_tokens=40)


def test_a_run_reports_its_tokens_by_kind_and_model_and_what_they_cost(
    chain: ProjectStore,
) -> None:
    prices = chain.root.parent / ".masterba" / "prices.json"
    prices.parent.mkdir(parents=True, exist_ok=True)
    prices.write_text(
        json.dumps(
            {
                "currency": "USD",
                "models": {
                    "std": {"input": 3, "output": 15, "cache_read": 0.3},
                    "strong": {"input": 15, "output": 75},
                },
            }
        ),
        encoding="utf-8",
    )
    models = happy_models()
    for name in ("std", "strong"):
        models.fakes[name] = Cached(list(models.fakes[name].responses))
    lines: list[str] = []
    token = PROGRESS.set(lines.append)
    try:
        result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    finally:
        PROGRESS.reset(token)
    assert result.status is TeamRunStatus.DONE, result.escalations

    # the summary: the run and each model, new input, read from the cache, output
    tokens = impl_summary(result)["tokens"]
    assert tokens["by_model"]["std"] == {
        "calls": 3,
        "input_new": 180,
        "input_cached": 120,
        "output": 150,
    }
    assert tokens["by_model"]["strong"]["input_cached"] == 5 * 40
    assert tokens["input_cached"] == 8 * 40
    assert tokens["input_new"] + tokens["input_cached"] + tokens["output"] == result.tokens_used

    # the report: calls by model, and what they cost
    report = get_report(chain)
    by_model = {c.name: c for c in report.calls if c.by == "model"}
    assert set(by_model) == {"scout", "strong", "light", "std", "reader"}
    assert by_model["std"].tokens_cached == 120 and by_model["std"].tokens_in == 300
    cost = report.cost
    assert cost is not None and cost.currency == "USD"
    assert cost.by_model["std"] == pytest.approx((180 * 3 + 120 * 0.3 + 150 * 15) / 1e6)
    # no cache price: its cached tokens are priced as input, and the report says so
    assert cost.by_model["strong"] == pytest.approx((500 * 15 + 250 * 75) / 1e6)
    assert cost.cache_priced_as_input == ["strong"]
    assert cost.unpriced == ["light", "reader", "scout"]
    assert cost.total == pytest.approx(cost.by_model["std"] + cost.by_model["strong"])

    # while it runs: what each slice cost when it turns green
    green = [line for line in lines if line.endswith(" out)") and ": green (" in line]
    assert len(green) == 3
    assert green[0].startswith(f"{result.run_id} SL-01: green (")
    assert " new, " in green[0] and " cached, " in green[0]

    # the Excel report: the model rows of its calls and the costs
    wb = load_workbook(io.BytesIO(code_report_bytes(chain)))
    calls = [row[0] for row in wb["AI呼び出し"].iter_rows(values_only=True)]
    assert "モデル" in calls
    sheet = [row for row in wb["トークン"].iter_rows(values_only=True)]
    assert ("費用 (USD)", "合計", cost.total) in sheet


def test_without_a_price_table_the_report_has_no_cost(chain: ProjectStore) -> None:
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert get_report(chain).cost is None
    assert impl_summary(result)["tokens"]["input_cached"] == 0
