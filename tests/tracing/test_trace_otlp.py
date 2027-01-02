"""Spec 64 section 6: a run's trace as OTLP JSON."""

from pathlib import Path

from masterba.tracing import RunTrace, read_trace, to_otlp
from masterba.tracing.otlp import trace_id


def _run(tmp_path: Path) -> list[dict[str, object]]:
    trace = RunTrace(tmp_path)
    trace.add(
        "open",
        {"run": "RUN-0003", "project": "PRJ-002", "stage": "SRS", "resumed": 0},
        at="2027-01-02T01:00:00.000Z",
    )
    trace.add("round", {"round": 1}, at="2027-01-02T01:00:00.500Z")
    trace.call(
        role="writer",
        model="big",
        at="2027-01-02T01:00:01.000Z",
        seconds=2.5,
        tokens=(1000, 300),
        cached=400,
        chars=9,
        result="accepted",
        tool="submit_srs",
        round=1,
    )
    trace.add("gate", {"role": "writer", "errors": 1}, at="2027-01-02T01:00:04.000Z")
    trace.call(
        role="coder",
        model="std",
        at="2027-01-02T01:00:05.000Z",
        seconds=1.0,
        tokens=(10, 5),
        cached=0,
        chars=1,
        result="accepted",
        step="slices",
        slice="SL-02",
        attempt=3,
    )
    trace.add(
        "finish",
        {"status": "escalated", "rounds": 1, "tokens": 1315},
        at="2027-01-02T01:00:06.000Z",
    )
    return read_trace(tmp_path)


def _attrs(span: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}
    for item in span["attributes"]:  # type: ignore[attr-defined]
        (value,) = item["value"].values()
        out[item["key"]] = value
    return out


def test_one_trace_a_root_span_and_one_span_per_call(tmp_path: Path) -> None:
    data = to_otlp(_run(tmp_path), "PRJ-002", "RUN-0003")
    (resource,) = data["resourceSpans"]
    assert _attrs(resource["resource"]) == {"service.name": "masterba"}
    (scope,) = resource["scopeSpans"]
    root, first, second = scope["spans"]
    tid = trace_id("PRJ-002", "RUN-0003")
    assert len(tid) == 32 and tid == trace_id("PRJ-002", "RUN-0003")
    assert {s["traceId"] for s in scope["spans"]} == {tid}
    assert root["name"] == "masterba SRS RUN-0003" and "parentSpanId" not in root
    assert root["status"] == {"code": 2}
    assert _attrs(root)["masterba.status"] == "escalated"
    assert first["parentSpanId"] == second["parentSpanId"] == root["spanId"]
    assert len({s["spanId"] for s in scope["spans"]}) == 3
    assert first["name"] == "writer submit_srs"
    assert first["startTimeUnixNano"] == "1798851601000000000"
    assert first["endTimeUnixNano"] == "1798851603500000000"
    assert root["startTimeUnixNano"] == "1798851600000000000"
    assert root["endTimeUnixNano"] == "1798851606000000000"
    assert _attrs(first) == {
        "gen_ai.request.model": "big",
        "gen_ai.usage.input_tokens": "1000",
        "gen_ai.usage.output_tokens": "300",
        "masterba.input_cached": "400",
        "masterba.role": "writer",
        "masterba.result": "gate failed",
        "masterba.round": "1",
        "masterba.tool": "submit_srs",
    }
    assert first["status"] == {"code": 2}
    assert second["name"] == "coder slices" and second["status"] == {"code": 1}
    assert _attrs(second)["masterba.slice"] == "SL-02"
    assert _attrs(second)["masterba.attempt"] == "3"


def test_an_empty_trace_has_no_span() -> None:
    (resource,) = to_otlp([], "PRJ-001", "RUN-0001")["resourceSpans"]
    assert resource["scopeSpans"][0]["spans"] == []
