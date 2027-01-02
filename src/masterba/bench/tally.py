"""Counts what the models of a benchmark run were asked and what they spent (spec 17 section 3).

Each model a stage gets is wrapped once; the count is kept per model and kind: calls, new
input, input read from the cache, output, and answers that could not be read, whose tokens are
charged too (gap B3 of docs/next-steps.md).
"""

from dataclasses import dataclass, field

from masterba.accounts.prices import PriceTable
from masterba.llm.base import LLM, LLMOutputError, LLMResult, T

# Spec 73 section 5: `estimated` counts the calls whose tokens the endpoint did not report.
KINDS = ("calls", "input_new", "input_cached", "output", "unusable", "estimated")


@dataclass
class Tally:
    by_model: dict[str, dict[str, int]] = field(default_factory=dict)

    def _row(self, model: str) -> dict[str, int]:
        return self.by_model.setdefault(model, dict.fromkeys(KINDS, 0))

    def add(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached: int,
        *,
        unusable: bool,
        estimated: bool = False,
    ) -> None:
        row = self._row(model)
        row["calls"] += 1
        row["input_new"] += max(input_tokens - cached, 0)
        row["input_cached"] += cached
        row["output"] += output_tokens
        row["unusable"] += int(unusable)
        row["estimated"] += int(estimated)

    def snapshot(self) -> dict[str, dict[str, int]]:
        return {m: dict(row) for m, row in sorted(self.by_model.items())}


def tokens_total(by_model: dict[str, dict[str, int]]) -> int:
    return sum(r["input_new"] + r["input_cached"] + r["output"] for r in by_model.values())


def since(
    after: dict[str, dict[str, int]], before: dict[str, dict[str, int]]
) -> dict[str, dict[str, int]]:
    """What was counted between two snapshots, models with no call left out."""
    out: dict[str, dict[str, int]] = {}
    for model, row in after.items():
        old = before.get(model, dict.fromkeys(KINDS, 0))
        diff = {k: row.get(k, 0) - old.get(k, 0) for k in KINDS}
        if diff["calls"]:
            out[model] = diff
    return out


def cost(by_model: dict[str, dict[str, int]], prices: PriceTable | None) -> dict[str, float] | None:
    """The cost per model (spec 56 section 3); None without prices, unpriced models left out."""
    if prices is None or prices.empty:
        return None
    out: dict[str, float] = {}
    for model, row in by_model.items():
        price = prices.models.get(model)
        if price is None:
            continue
        cached = row["input_cached"]
        out[model] = round(price.cost(row["input_new"] + cached, row["output"], cached), 6)
    return out


@dataclass
class TallyLLM:
    inner: LLM
    model: str
    tally: Tally

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        try:
            result = self.inner.generate(
                system=system, user=user, output=output, tool_name=tool_name
            )
        except LLMOutputError as error:
            self.tally.add(
                self.model,
                error.input_tokens,
                error.output_tokens,
                0,
                unusable=True,
                estimated=error.estimated,
            )
            raise
        self.tally.add(
            self.model,
            result.input_tokens,
            result.output_tokens,
            result.cached_tokens,
            unusable=False,
            estimated=result.estimated,
        )
        return result


__all__ = ["KINDS", "Tally", "TallyLLM", "cost", "since", "tokens_total"]
