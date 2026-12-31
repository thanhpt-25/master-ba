"""Answers model calls from the transcripts of a recorded run (spec 53).

A run's transcripts hold every request as `NNN-round-R-<tool>-request.txt` and its answer as the
next file, `NNN-round-R-<tool>-response.txt` (`team.workspace.RecordingLLM`). `ReplayLLM` gives
those answers back in their order, so a changed harness can be tried on the real data of a run
without calling a model. The first call that differs from the record stops the run like Ctrl-C.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from masterba.llm.base import LLMError, LLMOutputError, LLMResult, T
from masterba.llm.probe import PROBE_TOOL

REPORT = "replay.json"
_NAME = re.compile(r"^(\d+)-round-\d+-(.+)\.txt$")
_SHOWN = re.compile(r'<(file|surface) path="([^"]+)">')
_SEPARATOR = "\n\n--- user ---\n\n"

Answer = Literal["answer", "unreadable", "no answer"]


class ReplayStop(KeyboardInterrupt):
    """The harness asked for a call the record does not hold next.

    It is a `KeyboardInterrupt` on purpose: the run stops the way Ctrl-C stops it (green
    slices are kept), and no broad `except Exception` of the harness swallows it.
    """


@dataclass(frozen=True)
class RecordedCall:
    number: int  # the number of the request's transcript file
    file: str
    tool: str
    request: str
    answer: Answer
    text: str  # the recorded answer, or the reason it could not be used


def _entries(folder: Path) -> list[tuple[int, str, Path]]:
    out: list[tuple[int, str, Path]] = []
    for path in folder.iterdir():
        match = _NAME.match(path.name)
        if match and path.is_file():
            out.append((int(match.group(1)), match.group(2), path))
    return sorted(out, key=lambda e: e[0])


def read_record(folder: Path, after: int = 0) -> list[RecordedCall]:
    """The calls recorded in a transcripts folder whose request file is numbered above `after`."""
    entries = _entries(folder)
    calls: list[RecordedCall] = []
    for index, (number, name, path) in enumerate(entries):
        if number <= after or not name.endswith("-request"):
            continue
        tool = name[: -len("-request")]
        nxt = entries[index + 1] if index + 1 < len(entries) else None
        answer: Answer = "no answer"
        text = "the recorded call got no answer"
        if nxt is not None and nxt[1] == f"{tool}-response":
            answer, text = "answer", nxt[2].read_text(encoding="utf-8")
        elif nxt is not None and nxt[1].endswith("-unusable"):
            answer, text = "unreadable", nxt[2].read_text(encoding="utf-8").strip()
        calls.append(
            RecordedCall(number, path.name, tool, path.read_text(encoding="utf-8"), answer, text)
        )
    return calls


def shown_files(text: str) -> set[str]:
    """The files a request shows in full or as a surface."""
    return {f"{kind}:{path}" for kind, path in _SHOWN.findall(text)}


def _request_chars(recorded: str) -> int:
    """The characters of a recorded request as `_Measured` counts them (system and user)."""
    text = recorded[:-1] if recorded.endswith("\n") else recorded
    return len(text) - (len(_SEPARATOR) if _SEPARATOR in text else 0)


@dataclass
class ReplayLLM:
    """Answers calls from a record; one instance serves every model name of a run."""

    record: list[RecordedCall]
    source: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)
    difference: dict[str, Any] | None = None
    _next: int = 0

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        if tool_name == PROBE_TOOL:  # the preflight's probe uses no record
            return LLMResult(output.model_validate({"ready": True}), 0, 0)
        if self.difference is not None:
            raise ReplayStop(self._stop_text())
        number = len(self.calls) + 1
        if self._next >= len(self.record):
            self.difference = {"call": number, "asked": tool_name, "recorded": None, "file": None}
            raise ReplayStop(self._stop_text())
        recorded = self.record[self._next]
        if recorded.tool != tool_name:
            self.difference = {
                "call": number,
                "asked": tool_name,
                "recorded": recorded.tool,
                "file": recorded.file,
            }
            raise ReplayStop(self._stop_text())
        self._next += 1
        now = f"{system}{_SEPARATOR}{user}"
        before, after = shown_files(recorded.request), shown_files(now)
        self.calls.append(
            {
                "call": number,
                "file": recorded.file,
                "tool": tool_name,
                "chars_recorded": _request_chars(recorded.request),
                "chars_now": len(system) + len(user),
                "dropped": sorted(before - after),
                "added": sorted(after - before),
                "answer": recorded.answer,
            }
        )
        if recorded.answer == "unreadable":
            raise LLMOutputError(f"replayed: {recorded.text}")
        if recorded.answer == "no answer":
            raise LLMError(f"replayed: {recorded.text}")
        return LLMResult(output.model_validate_json(recorded.text), 0, 0)

    def factory(self, _model: str) -> "ReplayLLM":
        """The client for every model name of the run (`ModelPicker.factory`)."""
        return self

    def _stop_text(self) -> str:
        d = self.difference or {}
        if d.get("recorded") is None:
            return f"replay: call {d.get('call')} ({d.get('asked')}) is past the end of the record"
        return (
            f"replay: call {d.get('call')} asks {d.get('asked')}, "
            f"the record has {d.get('recorded')} ({d.get('file')})"
        )

    def report(self) -> dict[str, Any]:
        left = len(self.record) - self._next
        ended = "diverged" if self.difference is not None else "finished"
        return {
            "source": self.source,
            "ended": ended,
            "answered": len(self.calls),
            "records_left": left,
            "difference": self.difference,
            "chars_recorded": sum(c["chars_recorded"] for c in self.calls),
            "chars_now": sum(c["chars_now"] for c in self.calls),
            "calls": self.calls,
        }

    def write_report(self, run_dir: Path) -> Path:
        run_dir.mkdir(parents=True, exist_ok=True)
        path = run_dir / REPORT
        text = json.dumps(self.report(), ensure_ascii=False, indent=2) + "\n"
        path.write_text(text, encoding="utf-8")
        return path


__all__ = ["REPORT", "RecordedCall", "ReplayLLM", "ReplayStop", "read_record", "shown_files"]
