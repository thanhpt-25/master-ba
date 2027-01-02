"""What a run paid for: one line per model call and per stop (spec 47 section 3).

`runs/RUN-####/calls.jsonl` and `stops.jsonl` stay local, like the transcripts; the report of
the run carries their sums.
"""

import json
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

from masterba.impl.stops import StopClass
from masterba.llm import LLM, LLMError, LLMOutputError, LLMResult
from masterba.llm.base import T
from masterba.models import CallTotals
from masterba.tracing import RunTrace, now

CALLS = "calls.jsonl"
STOPS = "stops.jsonl"
Stage = Literal["readiness", "plan", "slices", "redo", "early", "system", "decision"]
Outcome = Literal["accepted", "asked for files", "gate failed", "unreadable", "no answer"]
ALL_SLICES = "-"  # a call that belongs to no single slice


def _read(path: Path) -> list[dict[str, Any]]:
    """The lines of a ledger; a line cut by a crash is skipped."""
    out: list[dict[str, Any]] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _line(row: dict[str, Any]) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"


@dataclass
class RunLedger:
    run_dir: Path
    stage: Stage = "plan"
    slice_id: str = ALL_SLICES
    cause: str = ""  # what the calls of the system step are for (section 6.3)
    limit: int | None = None  # characters a brief should stay under (section 6.4)
    _attempts: dict[tuple[str, str, str], int] | None = field(default=None, repr=False)

    def at(self, stage: Stage, slice_id: str = ALL_SLICES) -> None:
        """What the next calls are for."""
        self.stage, self.slice_id = stage, slice_id

    def _attempt(self, role: str) -> int:
        if self._attempts is None:  # a resumed run counts on
            self._attempts = {}
            for row in self.calls():
                key = (str(row.get("stage")), str(row.get("slice")), str(row.get("role")))
                self._attempts[key] = self._attempts.get(key, 0) + 1
        key = (self.stage, self.slice_id, role)
        self._attempts[key] = self._attempts.get(key, 0) + 1
        return self._attempts[key]

    def add(
        self,
        role: str,
        model: str,
        chars: int,
        tokens: tuple[int, int],
        seconds: float,
        to: Outcome,
        cached: int = 0,
        at: str | None = None,
    ) -> None:
        row = {
            "stage": self.stage,
            "slice": self.slice_id,
            **({"cause": self.cause} if self.cause else {}),
            "role": role,
            "model": model,
            "attempt": self._attempt(role),
            "chars": chars,
            "tokens_in": tokens[0],
            "tokens_out": tokens[1],
            **({"tokens_cached": cached} if cached else {}),
            **({"over_limit": True} if self.limit and chars > self.limit else {}),
            "seconds": round(seconds, 1),
            "result": to,
        }
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with (self.run_dir / CALLS).open("a", encoding="utf-8") as out:
            out.write(_line(row))
        # Spec 64: the same call in the run's trace, with its time and no cause text.
        RunTrace(self.run_dir).call(
            role=role,
            model=model,
            at=at or now(),
            seconds=seconds,
            tokens=tokens,
            cached=cached,
            chars=chars,
            result=to,
            step=self.stage,
            slice=self.slice_id,
            attempt=row["attempt"],
        )

    def refused(self, role: str, to: Outcome = "gate failed") -> None:
        """A gate or a test step refused the last answer of this role, or it asked for files."""
        rows = self.calls()
        for row in reversed(rows):
            if row.get("role") == role:
                if row.get("result") != "accepted":
                    return
                row["result"] = to
                text = "".join(_line(r) for r in rows)
                (self.run_dir / CALLS).write_text(text, encoding="utf-8")
                RunTrace(self.run_dir).add("refused", {"role": role, "result": to})
                return

    def stopped(self, kind: StopClass, evidence: str, text: str) -> None:
        row = {"class": kind, "evidence": evidence, "stop": text, "stage": self.stage}
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with (self.run_dir / STOPS).open("a", encoding="utf-8") as out:
            out.write(_line(row))

    def calls(self) -> list[dict[str, Any]]:
        return _read(self.run_dir / CALLS)

    def stops(self) -> list[dict[str, Any]]:
        return _read(self.run_dir / STOPS)

    def wrap(self, llm: LLM, role: str, model: str) -> LLM:
        return _Measured(llm, self, role, model)


@dataclass
class _Measured:
    """Writes the ledger's line of every call it passes on."""

    inner: LLM
    ledger: RunLedger
    role: str
    model: str
    traced: ClassVar[bool] = True  # spec 64: a recorder around it writes no second trace line

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        chars = len(system) + len(user)
        at, start = now(), time.monotonic()

        def add(tokens: tuple[int, int], to: Outcome, cached: int = 0) -> None:
            seconds = time.monotonic() - start
            self.ledger.add(self.role, self.model, chars, tokens, seconds, to, cached, at)

        try:
            result = self.inner.generate(
                system=system, user=user, output=output, tool_name=tool_name
            )
        except LLMOutputError as error:
            add((error.input_tokens, error.output_tokens), "unreadable")
            raise
        except LLMError:
            add((0, 0), "no answer")
            raise
        add((result.input_tokens, result.output_tokens), "accepted", result.cached_tokens)
        return result


def token_split(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """New input, input read from the cache and output, for the run and per model (spec 56)."""
    by_model: dict[str, dict[str, int]] = {}
    for row in rows:
        into = by_model.setdefault(
            str(row.get("model") or ALL_SLICES),
            {"calls": 0, "input_new": 0, "input_cached": 0, "output": 0},
        )
        cached = int(row.get("tokens_cached") or 0)
        into["calls"] += 1
        into["input_new"] += int(row.get("tokens_in") or 0) - cached
        into["input_cached"] += cached
        into["output"] += int(row.get("tokens_out") or 0)
    total = {
        key: sum(m[key] for m in by_model.values())
        for key in ("input_new", "input_cached", "output")
    }
    return {**total, "by_model": dict(sorted(by_model.items()))}


def split_line(split: dict[str, Any]) -> str:
    """`412000 tokens: 350000 new, 40000 cached, 22000 out`"""
    new, cached, out = split["input_new"], split["input_cached"], split["output"]
    return f"{new + cached + out} tokens: {new} new, {cached} cached, {out} out"


def call_totals(rows: Iterable[dict[str, Any]]) -> list[CallTotals]:
    """The calls summed by stage, role, model, slice and cause, the largest input first in each."""
    sums: dict[tuple[str, str], dict[str, float]] = {}
    for row in rows:
        for by in ("stage", "role", "model", "slice", "cause"):
            key = str(row.get(by, ALL_SLICES))
            if key == ALL_SLICES:
                continue
            into = sums.setdefault((by, key), {})
            into["calls"] = into.get("calls", 0) + 1
            for name in ("chars", "tokens_in", "tokens_out", "tokens_cached", "seconds"):
                into[name] = into.get(name, 0) + float(row.get(name) or 0)
            if row.get("result") not in ("accepted", "asked for files"):
                into["refused"] = into.get("refused", 0) + 1
    order = {"stage": 0, "role": 1, "model": 2, "slice": 3, "cause": 4}
    ranked = sorted(sums.items(), key=lambda kv: (order[kv[0][0]], -kv[1]["chars"], kv[0][1]))
    return [
        CallTotals(
            by=by,
            name=name,
            calls=int(v["calls"]),
            refused=int(v.get("refused", 0)),
            chars=int(v["chars"]),
            tokens_in=int(v["tokens_in"]),
            tokens_out=int(v["tokens_out"]),
            tokens_cached=int(v["tokens_cached"]),
            seconds=round(v["seconds"], 1),
        )
        for (by, name), v in ranked
    ]


def stop_counts(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        kind = str(row.get("class", "unknown"))
        out[kind] = out.get(kind, 0) + 1
    return dict(sorted(out.items()))


__all__ = ["RunLedger", "call_totals", "split_line", "stop_counts", "token_split"]
