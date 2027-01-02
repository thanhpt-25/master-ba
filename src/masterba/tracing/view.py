"""Reading a run's trace: the timeline, the sums by part, role and model (spec 64 section 5)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from masterba.tracing.trace import TRACE

KINDS = ("input_new", "input_cached", "output")
ACCEPTED = "accepted"


def read_trace(run_dir: Path) -> list[dict[str, Any]]:
    """The lines of `trace.jsonl`; a line cut by a crash is skipped."""
    path = run_dir / TRACE
    out: list[dict[str, Any]] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("kind"), str):
            out.append(row)
    return out


def _time(row: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(row.get("at")))
    except ValueError:
        return None


def _mark(entries: list[dict[str, Any]], role: str, result: str) -> None:
    """The last accepted call of `role` did not stand (the rule of `RunLedger.refused`)."""
    for entry in reversed(entries):
        if entry["kind"] == "call" and entry.get("role") == role:
            if entry.get("result") == ACCEPTED:
                entry["result"] = result
            return


def timeline(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every line with its offset from the run's first line; calls with their final result."""
    times = [t for t in map(_time, rows) if t is not None]
    start = min(times) if times else None
    entries: list[dict[str, Any]] = []
    current = 0
    for row in rows:
        entry = dict(row)
        moment = _time(row)
        entry["offset"] = round((moment - start).total_seconds(), 3) if moment and start else 0.0
        kind = row["kind"]
        if kind == "round":
            current = int(row.get("round") or current + 1)
        elif kind == "call":
            if "round" not in entry and "attempt" not in entry:
                entry["round"] = current
        elif kind == "gate" and int(row.get("errors") or 0) > 0:
            _mark(entries, str(row.get("role")), "gate failed")
        elif kind == "refused":
            _mark(entries, str(row.get("role")), str(row.get("result") or "gate failed"))
        entries.append(entry)
    return entries


def _empty() -> dict[str, Any]:
    return {"calls": 0, "refused": 0, **dict.fromkeys(KINDS, 0), "seconds": 0.0}


def _add(into: dict[str, Any], call: dict[str, Any]) -> None:
    into["calls"] += 1
    if call.get("result") != ACCEPTED and call.get("result") != "asked for files":
        into["refused"] += 1
    for kind in KINDS:
        into[kind] += int(call.get(kind) or 0)
    into["seconds"] = round(into["seconds"] + float(call.get("seconds") or 0), 3)


def _part(call: dict[str, Any]) -> str:
    if call.get("step"):
        return str(call["step"])
    return f"round {call.get('round', 0)}"


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The run, its calls and tokens, and the calls by part, role and model."""
    entries = timeline(rows)
    opened = [e for e in entries if e["kind"] == "open"]
    finished = [e for e in entries if e["kind"] == "finish"]
    calls = [e for e in entries if e["kind"] == "call"]
    first = opened[0] if opened else {}
    total = _empty()
    by: dict[str, dict[str, dict[str, Any]]] = {"part": {}, "role": {}, "model": {}}
    for call in calls:
        _add(total, call)
        keys = {"part": _part(call), "role": str(call.get("role") or "-")}
        keys["model"] = str(call.get("model") or "-")
        for name, key in keys.items():
            _add(by[name].setdefault(key, _empty()), call)
    wall = entries[-1]["offset"] if entries else 0.0
    return {
        "run": first.get("run"),
        "project": first.get("project"),
        "stage": first.get("stage"),
        "trigger": first.get("trigger"),
        "resumed": max((int(e.get("resumed") or 0) for e in opened), default=0),
        "status": finished[-1].get("status") if finished else None,
        "rounds": max(
            (int(e.get("round") or 0) for e in entries if e["kind"] == "round"), default=0
        ),
        "calls": total["calls"],
        "refused": total["refused"],
        "tokens": {kind: total[kind] for kind in KINDS},
        "seconds_in_calls": total["seconds"],
        "seconds": wall,
        "by_part": by["part"],
        "by_role": dict(sorted(by["role"].items())),
        "by_model": dict(sorted(by["model"].items())),
    }


def _tokens(row: dict[str, Any]) -> str:
    new, cached, out = (int(row.get(k) or 0) for k in KINDS)
    return f"{new + cached + out} tokens: {new} new, {cached} cached, {out} out"


def _line(entry: dict[str, Any]) -> str:
    at = f"+{entry['offset']:.1f}s"
    kind = entry["kind"]
    if kind == "call":
        where = entry.get("tool") or entry.get("step") or ""
        if entry.get("slice") and entry["slice"] != "-":
            where = f"{where} {entry['slice']}"
        turn = f"a{entry['attempt']}" if "attempt" in entry else f"r{entry.get('round', 0)}"
        model = entry.get("model") or "-"
        return (
            f"{at:>9}  {turn:<4} {entry.get('role', '-')}  {where}  {model}  "
            f"{_tokens(entry)}  {float(entry.get('seconds') or 0):.1f}s  {entry.get('result')}"
        )
    if kind == "round":
        return f"{at:>9}  round {entry.get('round')}"
    if kind == "gate":
        errors = int(entry.get("errors") or 0)
        return f"{at:>9}  gate {entry.get('role')}: " + (
            f"{errors} error(s)" if errors else "passed"
        )
    if kind == "review":
        return f"{at:>9}  QA {entry.get('artifact')}: {entry.get('blocking')} blocking"
    if kind == "refused":
        return f"{at:>9}  {entry.get('role')}: {entry.get('result')}"
    if kind == "open":
        again = f" (resume {entry['resumed']})" if entry.get("resumed") else ""
        return f"{at:>9}  opened{again}"
    if kind == "finish":
        return f"{at:>9}  {entry.get('status')} after {entry.get('rounds')} round(s)"
    return f"{at:>9}  {kind}"


def _table(title: str, groups: dict[str, dict[str, Any]]) -> list[str]:
    lines = [title]
    for name, row in groups.items():
        lines.append(
            f"  {name}: {row['calls']} call(s), {row['refused']} not accepted, "
            f"{_tokens(row)}, {row['seconds']:.1f}s"
        )
    return lines


def render_text(summary: dict[str, Any], entries: list[dict[str, Any]]) -> str:
    """What `masterba run trace` prints."""
    head = (
        f"{summary['run']} {summary['project']} {summary['stage']}: {summary['status'] or 'open'}"
    )
    if summary["resumed"]:
        head += f", resumed {summary['resumed']} time(s)"
    lines = [
        head,
        f"{summary['calls']} call(s), {summary['refused']} not accepted, "
        f"{_tokens(summary['tokens'])}; {summary['seconds_in_calls']:.1f}s in calls, "
        f"{summary['seconds']:.1f}s in all",
        "",
        *_table("By part", summary["by_part"]),
        *_table("By role", summary["by_role"]),
        *_table("By model", summary["by_model"]),
        "",
        "Timeline",
        *(_line(e) for e in entries),
    ]
    return "\n".join(lines) + "\n"


__all__ = ["read_trace", "render_text", "summarize", "timeline"]
