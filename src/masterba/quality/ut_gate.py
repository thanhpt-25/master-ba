"""Gate 1 of the UT quality gates (spec 44): does a UT case keep what the acceptance step checks?

An English Gherkin intake says what is observed in its `Then` steps ("Then expect the path used
to be ..."). A UT case that names none of those observed things in its expected result or steps
checks something else: a test written from it can pass while the acceptance step would fail.

The rule is deterministic and advisory. It compares words, not meaning, so it is a prompt for
the reviewer, never a reason to reject a document on its own.
"""

import re
from collections.abc import Iterable, Sequence

from masterba.models import Payload, payload_items
from masterba.models.enums import ItemStatus, Level
from masterba.models.payloads import TestCaseItem
from masterba.quality.lint import Finding

STOP_WORDS = frozenset(
    {
        *("then", "and", "but", "the", "a", "an", "to", "be", "is", "are", "was", "it", "its"),
        *("of", "in", "on", "for", "with", "should", "expect", "expects", "used", "value"),
        *("values", "equal", "equals", "have", "has", "as", "that", "this", "which", "by"),
        *("at", "from"),
    }
)
_THEN = re.compile(r"^\s*Then\b")
_LITERAL = re.compile(r'"[^"]*"|<[^>]*>')
_WORD = re.compile(r"[a-z][a-z_-]+")
_SUFFIX = re.compile(r"(ies|es|s|ed|ing)$")
MAX_TARGETS_SHOWN = 3


def content_words(text: str) -> frozenset[str]:
    """Lower-case words of three letters or more, without stop words, crudely stemmed."""
    return frozenset(
        _SUFFIX.sub("", w)
        for w in _WORD.findall(text.lower())
        if w not in STOP_WORDS and len(w) > 2
    )


def acceptance_targets(intake: str) -> list[frozenset[str]]:
    """One word set per `Then` step of an intake; quoted values and <placeholders> left out."""
    text = _LITERAL.sub("", intake)
    found = (content_words(line) for line in text.splitlines() if _THEN.match(line))
    return [words for words in found if words]


def _case_words(case: TestCaseItem) -> frozenset[str]:
    return content_words(" ".join([case.expected, *case.steps]))


def lint_acceptance_targets(content: Payload, targets: Sequence[frozenset[str]]) -> list[Finding]:
    """UTQ-01 for each active UT case that shares no word with any `Then` step of the intake."""
    if not targets:
        return []
    shown = ", ".join("/".join(sorted(t)) for t in _distinct(targets)[:MAX_TARGETS_SHOWN])
    found: list[Finding] = []
    for item in payload_items(content):
        if not isinstance(item, TestCaseItem) or item.status is not ItemStatus.ACTIVE:
            continue
        if item.level is not Level.UT:
            continue
        words = _case_words(item)
        if any(target & words for target in targets):
            continue
        found.append(
            Finding(
                "UTQ-01",
                item.test_id,
                "the expected result and steps name nothing the acceptance steps observe "
                f"({shown}): check that the case tests the same thing, or say why not",
            )
        )
    return found


def _distinct(targets: Iterable[frozenset[str]]) -> list[frozenset[str]]:
    seen: list[frozenset[str]] = []
    for target in targets:
        if target not in seen:
            seen.append(target)
    return seen
