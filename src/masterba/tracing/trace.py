"""The writer of `runs/RUN-####/trace.jsonl` (spec 64 section 2).

Numbers, names of roles, tools and models, and ids only: no prompt, no answer, no document
text, so the file is committed with the run record.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TRACE = "trace.jsonl"


def now() -> str:
    """The time of a line: UTC, ISO 8601 with milliseconds."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class RunTrace:
    run_dir: Path

    @property
    def path(self) -> Path:
        return self.run_dir / TRACE

    def add(self, kind: str, fields: dict[str, Any], at: str | None = None) -> None:
        """Append one line; nothing is written when the run has no folder (a test's bare team)."""
        if not self.run_dir.is_dir():
            return
        row = {"kind": kind, "at": at or now(), **fields}
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    def call(
        self,
        *,
        role: str,
        model: str,
        at: str,
        seconds: float,
        tokens: tuple[int, int],
        cached: int,
        chars: int,
        result: str,
        **where: Any,
    ) -> None:
        """A model call: `where` is `tool` and `round`, or `step`, `slice` and `attempt`."""
        fields: dict[str, Any] = {
            "role": role,
            "model": model,
            "chars": chars,
            "input_new": max(tokens[0] - cached, 0),
            "input_cached": cached,
            "output": tokens[1],
            "seconds": round(seconds, 3),
            "result": result,
            **{k: v for k, v in where.items() if v not in (None, "")},
        }
        self.add("call", fields, at=at)


__all__ = ["TRACE", "RunTrace", "now"]
