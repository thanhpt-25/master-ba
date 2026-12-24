"""The sandbox that builds and tests generated code (spec 44 section 6).

Only the Protocol, the result types, the JUnit XML parser and a fake live here; the Docker
implementation is PR 44.2. Results come from the runner's machine-readable output, never from
text the generated code printed: stdout and stderr are kept as transcripts only.
"""

import re
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from masterba.models.enums import TestResult
from masterba.models.sandbox_clock import SandboxClock

MAX_JUNIT_BYTES = 5_000_000
MAX_TRANSCRIPT_CHARS = 200_000
_TC_ID = re.compile(r"TC[-_](UT|IT|ST|UAT)[-_](\d{4})")
_FORBIDDEN_XML = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


class SandboxStep(StrEnum):
    """One command of a stack profile (`profile.toml` `commands`)."""

    TYPECHECK = "typecheck"
    LINT = "lint"
    TEST_UNIT = "test_unit"
    TEST_IT = "test_it"
    TEST_ST = "test_st"
    COVERAGE = "coverage"


class Network(StrEnum):
    NONE = "none"
    # An internal network with only the app and a throw-away database; no route out.
    INTERNAL = "internal"


@dataclass(frozen=True)
class Limits:
    cpus: float = 2.0
    memory_mb: int = 2048
    pids: int = 512
    wall_seconds: int = 600
    network: Network = Network.NONE
    # The clock of the IT and ST steps (spec 45 section 6); the real clock by default.
    clock: SandboxClock = field(default_factory=SandboxClock)

    def __post_init__(self) -> None:
        if self.cpus <= 0 or self.memory_mb <= 0 or self.pids <= 0 or self.wall_seconds <= 0:
            raise ValueError("sandbox limits must be positive")


@dataclass(frozen=True)
class CaseOutcome:
    """One test of a JUnit report, with the test case ids its name carries."""

    name: str
    classname: str
    result: TestResult
    seconds: float = 0.0
    message: str = ""
    tc_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SandboxResult:
    step: SandboxStep
    exit_code: int
    cases: tuple[CaseOutcome, ...] = ()
    seconds: float = 0.0
    timed_out: bool = False
    # Set when the step's result file (JUnit XML, coverage JSON) was missing or unreadable.
    result_error: str | None = None
    coverage: Mapping[str, float] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    # The UTC time the step's clock started at, when it was moved (spec 45 section 6).
    clock: str | None = None

    @property
    def passed(self) -> bool:
        """True only for a clean exit with readable results and no failing or erroring case."""
        if self.timed_out or self.result_error is not None or self.exit_code != 0:
            return False
        bad = (TestResult.FAILED, TestResult.ERROR)
        return not any(c.result in bad for c in self.cases)

    def results_by_tc(self) -> dict[str, TestResult]:
        """The result per test case id; one failing test makes its case fail.

        A run that timed out or lost its result file counts every case it names as `error`.
        """
        rank = {
            TestResult.SKIPPED: 0,
            TestResult.PASSED: 1,
            TestResult.FAILED: 2,
            TestResult.ERROR: 3,
        }
        out: dict[str, TestResult] = {}
        for case in self.cases:
            result = case.result
            if self.timed_out or self.result_error is not None:
                result = TestResult.ERROR
            for tc in case.tc_ids:
                if tc not in out or rank[result] > rank[out[tc]]:
                    out[tc] = result
        return out


def tc_ids_in(*texts: str) -> tuple[str, ...]:
    """Test case ids named in test names (`TC-UT-0045`, `test_TC_UT_0045_...`), normalised."""
    found = {f"TC-{m.group(1)}-{m.group(2)}" for text in texts for m in _TC_ID.finditer(text)}
    return tuple(sorted(found))


class JUnitError(ValueError):
    """The JUnit XML is missing, too large, unsafe or not JUnit."""


def _outcome(case: ET.Element) -> tuple[TestResult, str]:
    for tag, result in (
        ("error", TestResult.ERROR),
        ("failure", TestResult.FAILED),
        ("skipped", TestResult.SKIPPED),
    ):
        node = case.find(tag)
        if node is not None:
            text = node.get("message") or (node.text or "")
            return result, text.strip()[:4000]
    return TestResult.PASSED, ""


def _properties(case: ET.Element) -> list[str]:
    return [p.get("value", "") for p in case.iter("property")]


def parse_junit(text: str) -> list[CaseOutcome]:
    """Parse one JUnit XML report (Jest, Vitest, pytest and Playwright all write this format)."""
    if len(text.encode("utf-8")) > MAX_JUNIT_BYTES:
        raise JUnitError("JUnit report is too large")
    if _FORBIDDEN_XML.search(text):
        raise JUnitError("JUnit report declares a DOCTYPE or an entity")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise JUnitError(f"JUnit report is not XML: {error}") from error
    if root.tag not in ("testsuites", "testsuite"):
        raise JUnitError(f"not a JUnit report (root <{root.tag}>)")
    outcomes: list[CaseOutcome] = []
    for case in root.iter("testcase"):
        name = case.get("name", "")
        classname = case.get("classname", "")
        result, message = _outcome(case)
        try:
            seconds = float(case.get("time", "0") or 0)
        except ValueError:
            seconds = 0.0
        outcomes.append(
            CaseOutcome(
                name=name,
                classname=classname,
                result=result,
                seconds=seconds,
                message=message,
                tc_ids=tc_ids_in(name, classname, *_properties(case)),
            )
        )
    return outcomes


def read_junit_files(paths: Iterable[Path]) -> tuple[list[CaseOutcome], str | None]:
    """All cases of the given reports; the error names the first missing or unreadable one."""
    cases: list[CaseOutcome] = []
    files = sorted(paths)
    if not files:
        return [], "no JUnit report was written"
    for path in files:
        try:
            cases.extend(parse_junit(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, JUnitError) as error:
            return cases, f"{path.name}: {error}"
    return cases, None


def cut(text: str, limit: int = MAX_TRANSCRIPT_CHARS) -> str:
    """Keep the end of a long transcript, where runners print their summary."""
    return text if len(text) <= limit else "...\n" + text[-limit:]


_CASE = re.compile(r"TC-([A-Z]+)-(\d+)")


def selected_command(template: str, cases: Sequence[str]) -> str:
    """The command of a step for these test cases only; anything but an id is refused."""
    parts = [_CASE.fullmatch(c) for c in cases]
    if not parts or any(p is None for p in parts):
        raise ValueError(f"not test case ids: {list(cases)}")
    ids = [(p.group(1), p.group(2)) for p in parts if p is not None]
    pattern = "|".join(f"TC[-_]{level}[-_]{n}" for level, n in ids)
    names = " or ".join(f"TC_{level}_{n}" for level, n in ids)
    return template.replace("{pattern}", pattern).replace("{names}", names)


class Sandbox(Protocol):
    def run(
        self, workspace: Path, step: SandboxStep, limits: Limits, cases: Sequence[str] = ()
    ) -> SandboxResult:
        """Run a step; with `cases`, only those test cases (a step that cannot runs none)."""
        ...


class FakeSandbox:
    """Scripted results per step, for tests of everything around the sandbox.

    A step with no scripted result left fails with `result_error`, so a test that forgets to
    script a run never sees a pass.
    """

    def __init__(self, script: Mapping[SandboxStep, Iterable[SandboxResult]] | None = None):
        self._script = {step: deque(results) for step, results in (script or {}).items()}
        self.calls: list[tuple[Path, SandboxStep, Limits]] = []
        # Runs of selected cases (spec 47 section 6.2): scripted apart, no case ran without one.
        self._probes: deque[SandboxResult] = deque()
        self.probes: list[tuple[SandboxStep, tuple[str, ...]]] = []

    def add(self, *results: SandboxResult) -> None:
        for result in results:
            self._script.setdefault(result.step, deque()).append(result)

    def add_probe(self, *results: SandboxResult) -> None:
        self._probes.extend(results)

    def run(
        self, workspace: Path, step: SandboxStep, limits: Limits, cases: Sequence[str] = ()
    ) -> SandboxResult:
        if cases:
            self.probes.append((step, tuple(cases)))
            for result in self._probes:  # the next one scripted for this step
                if result.step is step:
                    self._probes.remove(result)
                    return result
            return SandboxResult(step, 0)
        self.calls.append((workspace, step, limits))
        queue = self._script.get(step)
        if not queue:
            return SandboxResult(step=step, exit_code=1, result_error="no scripted result")
        return queue.popleft()
