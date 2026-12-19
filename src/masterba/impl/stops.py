"""Why a run stopped, and what a person can do about it (spec 45 sections 4 and 4.1).

A run escalates only for the reasons of section 4. Each escalation text is mapped here, by code,
to one reason; the advice says what a person can do and never asks about the product's content.
"""

import re
from collections.abc import Sequence
from typing import Literal

StopReason = Literal["budget", "unreachable", "credential", "safety_limit", "no_progress"]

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
# A slice that made no progress: what a re-plan may split (section 4.1).
_STALL = re.compile(
    r"^(SL-\d+): (still not green|no progress|blockers remain|the test writer did not reach)"
)

ADVICE: dict[StopReason, str] = {  # whole literals: the web app matches them (api.js)
    "budget": "raise impl_token_budget in the project settings, then resume the run",
    "unreachable": "check the sandbox, Docker and the model gateway with `masterba doctor`, then resume the run",  # noqa: E501
    "credential": "give the project the key or credential the step needs, then resume the run",
    "safety_limit": "review the known gap and the decisions made by MasterBA in the run report; approve a Decision Record yourself or raise autonomous_dr_limit, then resume the run",  # noqa: E501
    "no_progress": "the team made no progress, after a re-plan where one was possible; review the run's log and where it stopped, then resume the run",  # noqa: E501
}


def reason_of(text: str) -> StopReason:
    """The reason of one escalation text; `no_progress` when nothing else applies."""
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
    first: tuple[StopReason, ...] = ("budget", "credential", "unreachable")
    for wanted in first:
        if wanted in reasons:
            return wanted
    if known_gap is not None and reason_of(known_gap) == "safety_limit":
        return "safety_limit"
    if "safety_limit" in reasons:
        return "safety_limit"
    return "no_progress"


def outside(escalations: Sequence[str]) -> bool:
    """True when a reason outside the team stopped the run (budget, sandbox, model, key)."""
    return any(reason_of(e) in {"budget", "unreachable", "credential"} for e in escalations)


def stalled_slice(escalations: Sequence[str]) -> str | None:
    """The slice a stall stopped on, when the run stopped on one (what a re-plan splits)."""
    for text in escalations:
        found = _STALL.match(text)
        if found:
            return found.group(1)
    return None


__all__ = ["ADVICE", "StopReason", "outside", "reason_of", "stalled_slice", "stop_reason"]
