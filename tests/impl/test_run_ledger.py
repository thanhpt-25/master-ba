"""The ledger of model calls and stops (spec 47 section 3)."""

from pathlib import Path

import pytest

from masterba.impl.ledger import RunLedger, call_totals, stop_counts
from masterba.impl.preflight import ModelsUnreachableError
from masterba.impl.stops import StopClass, stop_class
from masterba.llm import FakeLLM, LLMError, LLMOutputError
from masterba.llm.probe import ProbeAnswer

YES = ProbeAnswer(ready=True)


def ask(ledger: RunLedger, fake: FakeLLM, role: str = "coder") -> None:
    ledger.wrap(fake, role, "m").generate(
        system="abc", user="defg", output=ProbeAnswer, tool_name="t"
    )


def test_every_call_writes_a_line_with_its_result(tmp_path: Path) -> None:
    ledger = RunLedger(tmp_path)
    fake = FakeLLM([YES, LLMOutputError("bad", 7, 3), LLMError("down"), YES])
    ledger.at("slices", "SL-01")
    ask(ledger, fake)
    ledger.refused("coder")
    with pytest.raises(LLMOutputError):
        ask(ledger, fake)
    with pytest.raises(LLMError):
        ask(ledger, fake)
    ledger.refused("coder")  # what was never an answer stays what it is
    resumed = RunLedger(tmp_path, "slices", "SL-01")
    ask(resumed, fake)
    rows = resumed.calls()
    assert [r["result"] for r in rows] == ["gate failed", "unreadable", "no answer", "accepted"]
    assert [r["attempt"] for r in rows] == [1, 2, 3, 4]
    assert rows[0]["chars"] == 7 and rows[0]["stage"] == "slices" and rows[0]["slice"] == "SL-01"
    assert (rows[1]["tokens_in"], rows[1]["tokens_out"]) == (7, 3)


def test_the_sums_skip_a_cut_line_and_calls_of_no_slice(tmp_path: Path) -> None:
    ledger = RunLedger(tmp_path)
    ask(ledger, FakeLLM([YES]), "architect")
    ledger.at("slices", "SL-01")
    ask(ledger, FakeLLM([YES]))
    with (tmp_path / "calls.jsonl").open("a") as out:
        out.write('{"stage": "sl')
    totals = {(t.by, t.name): t.calls for t in call_totals(ledger.calls())}
    assert totals == {
        ("stage", "plan"): 1,
        ("stage", "slices"): 1,
        ("role", "architect"): 1,
        ("role", "coder"): 1,
        ("model", "m"): 2,  # spec 56
        ("slice", "SL-01"): 1,
    }


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("token budget exhausted (10/10)", "harness limit"),
        ("no progress: the re-plan of SL-02 failed its check 3 times: x", "harness limit"),
        ("system: design gap: no route creates an account", "design"),
        ("SL-02: the test writer did not reach a valid red in 4 attempts", "test"),
        ("system: the e2e writer did not cover the ST cases in 4 attempts", "test"),
        ("SL-02: no progress: the code gates failed 3 times: credential in a.ts", "code"),
        ("SL-02: blockers remain after 3 reviews: rate limit missing", "code"),
        ("SL-02: the reviewer's answer could not be read twice", "model"),
        ("model request failed: no answer within 900 seconds (2 tries)", "model"),
        (str(ModelsUnreachableError({"m": "x"})), "model"),
        ("system: the sandbox was lost: Docker is gone", "environment"),
        ("SL-02: still not green after 4 attempts of the coder", "unknown"),
        ("system: TC-ST-0001 still fail after 4 attempts of the coder", "unknown"),
    ],
)
def test_a_stop_has_one_class(text: str, kind: StopClass) -> None:
    assert stop_class(text) == kind


def test_stops_are_counted_by_class(tmp_path: Path) -> None:
    ledger = RunLedger(tmp_path)
    ledger.stopped("design", "38 ST case(s): 403", "system: design gap: x")
    ledger.stopped("unknown", "y", "y")
    ledger.stopped("design", "z", "z")
    assert stop_counts(ledger.stops()) == {"design": 2, "unknown": 1}


def test_a_long_request_and_cached_tokens_are_marked(tmp_path: Path) -> None:
    """Spec 47 section 6.4."""
    ledger = RunLedger(tmp_path, limit=6)
    ask(ledger, FakeLLM([YES]))
    ledger.refused("coder", "asked for files")
    ledger.add("coder", "m", 5, (100, 1), 0.1, "accepted", cached=60)
    first, second = ledger.calls()
    assert first["over_limit"] is True and "tokens_cached" not in first
    assert "over_limit" not in second and second["tokens_cached"] == 60
    total = next(t for t in call_totals(ledger.calls()) if t.by == "role")
    assert (total.calls, total.refused, total.tokens_cached) == (2, 0, 60)


def test_the_tokens_split_by_kind_for_the_run_and_each_model() -> None:
    """Spec 56 section 2."""
    from masterba.impl.ledger import split_line, token_split

    rows = [
        {"model": "a", "tokens_in": 100, "tokens_out": 10, "tokens_cached": 60},
        {"model": "a", "tokens_in": 50, "tokens_out": 5},
        {"model": "b", "tokens_in": 20, "tokens_out": 2},
    ]
    split = token_split(rows)
    assert split == {
        "input_new": 110,
        "input_cached": 60,
        "output": 17,
        "by_model": {
            "a": {"calls": 2, "input_new": 90, "input_cached": 60, "output": 15},
            "b": {"calls": 1, "input_new": 20, "input_cached": 0, "output": 2},
        },
    }
    assert split_line(split) == "187 tokens: 110 new, 60 cached, 17 out"
    assert token_split([])["by_model"] == {}
