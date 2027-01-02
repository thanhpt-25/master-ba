"""A run's trace as OTLP JSON, for an OpenTelemetry collector (spec 64 section 6).

Written to a file on request only; nothing is sent anywhere.
"""

import hashlib
from datetime import datetime
from typing import Any

from masterba.tracing.view import ACCEPTED, timeline

SERVICE = "masterba"
_OK, _ERROR = 1, 2  # Status.code of OTLP


def trace_id(project: str, run: str) -> str:
    return hashlib.sha256(f"{project}/{run}".encode()).hexdigest()[:32]


def _span_id(trace: str, number: int) -> str:
    return hashlib.sha256(f"{trace}/{number}".encode()).hexdigest()[:16]


def _nanos(at: str, plus: float = 0.0) -> str:
    moment = datetime.fromisoformat(at)
    return str(int(round((moment.timestamp() + plus) * 1_000_000)) * 1000)


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": str(value)}}


def _call_span(entry: dict[str, Any], trace: str, number: int, root: str) -> dict[str, Any]:
    where = entry.get("tool") or entry.get("step") or "call"
    attributes = [
        _attr("gen_ai.request.model", entry.get("model") or ""),
        _attr(
            "gen_ai.usage.input_tokens",
            int(entry.get("input_new") or 0) + int(entry.get("input_cached") or 0),
        ),
        _attr("gen_ai.usage.output_tokens", int(entry.get("output") or 0)),
        _attr("masterba.input_cached", int(entry.get("input_cached") or 0)),
        _attr("masterba.role", entry.get("role") or ""),
        _attr("masterba.result", entry.get("result") or ""),
    ]
    for key in ("round", "attempt"):
        if key in entry:
            attributes.append(_attr(f"masterba.{key}", int(entry[key] or 0)))
    for key in ("slice", "step", "tool"):
        if entry.get(key):
            attributes.append(_attr(f"masterba.{key}", entry[key]))
    accepted = entry.get("result") in (ACCEPTED, "asked for files")
    return {
        "traceId": trace,
        "spanId": _span_id(trace, number),
        "parentSpanId": root,
        "name": f"{entry.get('role', 'model')} {where}",
        "kind": 3,  # SPAN_KIND_CLIENT
        "startTimeUnixNano": _nanos(entry["at"]),
        "endTimeUnixNano": _nanos(entry["at"], float(entry.get("seconds") or 0)),
        "attributes": attributes,
        "status": {"code": _OK if accepted else _ERROR},
    }


def to_otlp(rows: list[dict[str, Any]], project: str, run: str) -> dict[str, Any]:
    """An `ExportTraceServiceRequest` with one root span for the run and one span per call."""
    entries = [e for e in timeline(rows) if e.get("at")]
    trace = trace_id(project, run)
    root = _span_id(trace, 0)
    spans: list[dict[str, Any]] = []
    stage = next((e.get("stage") for e in entries if e["kind"] == "open"), "") or ""
    status = next((e.get("status") for e in reversed(entries) if e["kind"] == "finish"), None)
    if entries:
        ends = [_nanos(e["at"], float(e.get("seconds") or 0)) for e in entries]
        spans.append(
            {
                "traceId": trace,
                "spanId": root,
                "name": f"{SERVICE} {stage} {run}".replace("  ", " "),
                "kind": 1,  # SPAN_KIND_INTERNAL
                "startTimeUnixNano": _nanos(entries[0]["at"]),
                "endTimeUnixNano": max(ends, key=int),
                "attributes": [
                    _attr("masterba.project", project),
                    _attr("masterba.run", run),
                    _attr("masterba.stage", stage),
                    _attr("masterba.status", status or "open"),
                ],
                "status": {"code": _ERROR if status == "escalated" else _OK},
            }
        )
    calls = [e for e in entries if e["kind"] == "call"]
    spans += [_call_span(e, trace, n, root) for n, e in enumerate(calls, start=1)]
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attr("service.name", SERVICE)]},
                "scopeSpans": [{"scope": {"name": "masterba.tracing"}, "spans": spans}],
            }
        ]
    }


__all__ = ["to_otlp", "trace_id"]
