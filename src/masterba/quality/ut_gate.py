"""Gate 1 of the UT quality gates (spec 48): does a UT case keep what the acceptance step checks?

An English Gherkin intake says what is observed in its `Then` steps ("Then expect the path used
to be ..."). A UT case that names none of those observed things in its expected result or steps
checks something else: a test written from it can pass while the acceptance step would fail.

A case is compared only with the scenarios its requirements cite (`traced_targets`). The words are
English, so the caller skips the rule when the documents are written in another language.

The rule is deterministic and advisory. It compares words, not meaning, so it is a prompt for
the reviewer, never a reason to reject a document on its own.
"""

import re
from collections.abc import Iterable, Mapping, Sequence

from masterba.models import Payload, payload_items
from masterba.models.enums import ItemStatus, Level
from masterba.models.payloads import TestCaseItem
from masterba.quality.lint import Finding
from masterba.trace_store import (
    ProjectStore,
    get_intake,
    list_intakes,
    list_requirements,
    upstream_nodes,
)

STOP_WORDS = frozenset(
    {
        *("then", "and", "but", "the", "a", "an", "to", "be", "is", "are", "was", "it", "its"),
        *("of", "in", "on", "for", "with", "should", "expect", "expects", "used", "value"),
        *("values", "equal", "equals", "have", "has", "as", "that", "this", "which", "by"),
        *("at", "from"),
    }
)
# A Markdown intake may write the step as a list item: `- Then ...`, `* Then ...`, `1. Then ...`.
_ITEM = r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?"
_STEP = re.compile(_ITEM + r"(Given|When|Then|And|But)\b")
_SCENARIO = re.compile(r"^[\s#*+-]*(?:Scenario(?: Outline| Template)?|Example)\s*:")
_CITATION = re.compile(r"^intake/([^#/]+)(?:#L(\d+)-L(\d+))?$")
_LITERAL = re.compile(r'"[^"]*"|<[^>]*>')
_WORD = re.compile(r"[a-z][a-z_-]+")
_VOWEL = re.compile(r"[aeiouy]")
_DOUBLED = re.compile(r"([bcdfghjklmnpqrstvwxz])\1$")
_FINAL_Y = re.compile(r"(?<=[^aeiou])y$")
_SIBILANT = ("s", "x", "z", "ch", "sh")
MAX_TARGETS_SHOWN = 3


def _stem(word: str) -> str:
    """One form for the inflections of a regular English word: submit, submits, submitted."""
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("es") and word[:-2].endswith(_SIBILANT):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if word.endswith("ied") and len(word) > 4:
        word = word[:-3] + "y"
    for suffix in ("ed", "ing"):
        rest = word.removesuffix(suffix)
        if rest != word and len(rest) > 2 and not rest.endswith("e") and _VOWEL.search(rest):
            word = rest
            break
    if len(word) > 3:
        word = _DOUBLED.sub(r"\1", _FINAL_Y.sub("i", word.removesuffix("e")))
    return word


def content_words(text: str) -> frozenset[str]:
    """Lower-case words of three letters or more, without stop words, stemmed."""
    return frozenset(
        _stem(w) for w in _WORD.findall(text.lower()) if w not in STOP_WORDS and len(w) > 2
    )


def _cited_lines(lines: Sequence[str], first: int, last: int) -> list[str]:
    """The scenarios that lines `first` to `last` (from 1) touch; every line when they touch none.

    A requirement often cites the `When` step only, so the citation is widened to its scenario.
    """
    starts = [n for n, line in enumerate(lines, 1) if _SCENARIO.match(line)]
    ends = [*(n - 1 for n in starts[1:]), len(lines)]
    touched = [(a, b) for a, b in zip(starts, ends, strict=False) if a <= last and first <= b]
    if not touched:
        return list(lines)
    return [line for a, b in touched for line in lines[a - 1 : b]]


def _observing_steps(lines: Iterable[str]) -> list[str]:
    """The `Then` steps, with each `And` or `But` that continues one."""
    steps: list[str] = []
    observing = False
    for line in lines:
        if _SCENARIO.match(line):
            observing = False
        elif step := _STEP.match(line):
            if step[1] not in ("And", "But"):
                observing = step[1] == "Then"
            if observing:
                steps.append(line)
    return steps


def acceptance_targets(intake: str, cited: tuple[int, int] | None = None) -> list[frozenset[str]]:
    """One word set per `Then` step; quoted values and <placeholders> left out.

    With `cited` (first and last line), only the steps of the scenarios those lines touch."""
    lines = intake.splitlines()
    if cited is not None:
        lines = _cited_lines(lines, *cited)
    found = (content_words(_LITERAL.sub("", step)) for step in _observing_steps(lines))
    return [words for words in found if words]


def traced_targets(store: ProjectStore, content: Payload) -> dict[str, list[frozenset[str]]]:
    """Per test id, the targets of the intake lines cited by the requirements the case traces to.

    A case that reaches no active requirement citing an intake has no entry; the missing link
    already shows in the upstream figure of the report."""
    intakes = {name: get_intake(store, name) for name in list_intakes(store)}
    by_requirement: dict[str, list[frozenset[str]]] = {}
    for requirement in list_requirements(store):
        cited = _CITATION.match(requirement.source_ref)
        if requirement.status is ItemStatus.ACTIVE and cited and cited[1] in intakes:
            span = (int(cited[2]), int(cited[3])) if cited[2] else None
            by_requirement[requirement.id] = acceptance_targets(intakes[cited[1]], span)
    cases = [item for item in payload_items(content) if isinstance(item, TestCaseItem)]
    upstream = upstream_nodes(store, [case.item_id for case in cases])
    found: dict[str, list[frozenset[str]]] = {}
    for case in cases:
        reached = sorted(upstream[case.item_id] & by_requirement.keys())
        targets = _distinct(t for ref in reached for t in by_requirement[ref])
        if targets:
            found[case.test_id] = targets
    return found


def _case_words(case: TestCaseItem) -> frozenset[str]:
    return content_words(" ".join([case.expected, *case.steps]))


def lint_acceptance_targets(
    content: Payload, targets_by_case: Mapping[str, Sequence[frozenset[str]]]
) -> list[Finding]:
    """UTQ-01 for each active UT case that shares no word with any of its own targets."""
    found: list[Finding] = []
    for item in payload_items(content):
        if not isinstance(item, TestCaseItem) or item.status is not ItemStatus.ACTIVE:
            continue
        if item.level is not Level.UT:
            continue
        targets = targets_by_case.get(item.test_id, ())
        words = _case_words(item)
        if not targets or any(target & words for target in targets):
            continue
        shown = ", ".join("/".join(sorted(t)) for t in _distinct(targets)[:MAX_TARGETS_SHOWN])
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
