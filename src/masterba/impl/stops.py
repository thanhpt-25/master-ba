"""Why a run stopped, and what a person can do about it (spec 45 sections 4 and 4.1).

A run escalates only for the reasons of section 4. Each escalation text is mapped here, by code,
to one reason; the advice says what a person can do and never asks about the product's content.
"""

import re
from collections.abc import Sequence
from typing import Literal

StopReason = Literal[
    "budget", "unreachable", "credential", "safety_limit", "no_progress", "requested"
]
# Spec 47 section 3: what the stop was about, for the count of causes.
StopClass = Literal[
    "test", "code", "design", "environment", "model", "harness limit", "request", "unknown"
]

# Spec 55 section 5: a person asked the run to stop at its next safe point.
_REQUESTED = re.compile(r"^stopped on request\b")
_BUDGET = re.compile(r"token budget|budget would be exceeded", re.IGNORECASE)
_UNREACHABLE = re.compile(
    r"sandbox|docker|could not be read|unusable|no answer|gateway|rate limit|usage limit|"
    r"timed out|cannot be reached|cannot reach",
    re.IGNORECASE,
)
_CREDENTIAL = re.compile(
    r"missing key|credential|api key|no key|secret is missing|not authenticated", re.IGNORECASE
)
# Refusals of the fail-closed checks of section 2 (`impl.decision.refusal`) and the DR limit.
_SAFETY = re.compile(
    r"would loosen|would remove|names items that do not exist|names no design item|"
    r"limit of \d+ decision|gave no description|could not be applied|propagation did not finish",
    re.IGNORECASE,
)
_NOT_PROPAGATED = "propagation did not finish"
# A slice that made no progress: what a re-plan may split (section 4.1).
_STALL = re.compile(
    r"^(SL-\d+): (still not green|no progress|blockers remain|the test writer did not reach)"
)

# Spec 47 section 4: a gap found before the build.
READINESS_GAP = "design readiness: design gap:"
# Spec 47 section 5.3: the smoke case failed; its message ("Invalid credentials") follows.
FIRST_PATH = "first path:"

ADVICE: dict[StopReason, str] = {  # whole literals: the web app matches them (api.js)
    "budget": "raise the limit the stop names (impl_token_budget, impl_slice_token_limit, impl_slice_average_limit or impl_system_token_limit) in the project settings; a running run reads them again at its next model call, a stopped one goes on when resumed",  # noqa: E501
    "unreachable": "check the sandbox, Docker and the model gateway with `masterba doctor`, then resume the run",  # noqa: E501
    "credential": "give the project the key or credential the step needs, then resume the run",
    "safety_limit": "review the known gap and the decisions made by MasterBA in the run report; approve a Decision Record yourself or raise autonomous_dr_limit, then resume the run",  # noqa: E501
    "no_progress": "the team made no progress, after a re-plan where one was possible; review the run's log and where it stopped, then resume the run",  # noqa: E501
    "requested": "the run stopped where it was asked to; resume it when it should go on",
}


def reason_of(text: str) -> StopReason:
    """The reason of one escalation text; `no_progress` when nothing else applies."""
    if _REQUESTED.search(text):
        return "requested"
    if text.startswith(READINESS_GAP):  # what follows is prose about the design, any word goes
        return "safety_limit"
    if text.startswith(FIRST_PATH):
        return "no_progress"
    if _NOT_PROPAGATED in text:  # what follows is the stop of a document run, any word goes
        return "safety_limit"
    if _BUDGET.search(text):
        return "budget"
    if _CREDENTIAL.search(text):
        return "credential"
    if _UNREACHABLE.search(text):
        return "unreachable"
    if _SAFETY.search(text):
        return "safety_limit"
    return "no_progress"


def stop_reason(escalations: Sequence[str], known_gap: str | None = None) -> StopReason:
    """One reason for a stopped run: the outside causes first, then the safety limits."""
    reasons = [reason_of(e) for e in escalations]
    first: tuple[StopReason, ...] = ("requested", "budget", "credential", "unreachable")
    for wanted in first:
        if wanted in reasons:
            return wanted
    if known_gap is not None and reason_of(known_gap) == "safety_limit":
        return "safety_limit"
    if "safety_limit" in reasons:
        return "safety_limit"
    return "no_progress"


def outside(escalations: Sequence[str]) -> bool:
    """True when something outside the team stopped the run (budget, sandbox, model, key, asked)."""
    kinds = {"budget", "unreachable", "credential", "requested"}
    return any(reason_of(e) in kinds for e in escalations)


# In order: the first pattern found names the class. The stops of the team come first, because
# what follows their head is the text of a reviewer or a gate and may hold any word.
_CLASSES: tuple[tuple[StopClass, re.Pattern[str]], ...] = (
    ("request", _REQUESTED),
    ("test", re.compile(r"^[^:]+: the (?:test|e2e) writer did not (?:reach|cover)", re.I)),
    ("design", re.compile(r"^[^:]+: design gap", re.I)),
    ("code", re.compile(r"^(?:SL-\d+|system|first path): (?:no progress|blockers remain)", re.I)),
    (
        "harness limit",
        re.compile(r"token budget|re-plan of \S+ failed its check|limit of \d+ decision", re.I),
    ),
    (
        "model",
        re.compile(
            r"model request failed|usage limit|rate limit|gateway|could not be read|unusable|"
            r"no answer|without an answer|api key",
            re.I,
        ),
    ),
    (
        "environment",
        re.compile(r"sandbox|docker|ran out of time|timed out|missing key|credential", re.I),
    ),
)


def stop_class(text: str) -> StopClass:
    """The class of one escalation text; `unknown` when the text does not say what is wrong."""
    for kind, pattern in _CLASSES:
        if pattern.search(text):
            return kind
    return "unknown"


def stalled_slice(escalations: Sequence[str]) -> str | None:
    """The slice a stall stopped on, when the run stopped on one (what a re-plan splits)."""
    for text in escalations:
        found = _STALL.match(text)
        if found:
            return found.group(1)
    return None


__all__ = [
    "ADVICE",
    "StopClass",
    "StopReason",
    "outside",
    "reason_of",
    "stalled_slice",
    "stop_class",
    "stop_reason",
]
