"""unit-test-design-agent: Detail Design -> UT test draft (spec 06 sections 2 and 4)."""

from collections.abc import Sequence

from pydantic import Field

from masterba.agents.detail_writer import (
    DetailDesignDraft,
    basic_view,
    detail_refs,
    detail_view,
)
from masterba.agents.focus import maybe_focus, tester_focus
from masterba.agents.patch import PATCH_INSTRUCTION, apply_items, keep, run_patch
from masterba.agents.requirements_analyst import (
    REPO_ROOT,
    language_problem,
    load_system_prompt,
)
from masterba.agents.test_writer import (
    CaseReplacement,
    DesignQuestion,
    DraftExclusion,
    DraftTestCase,
    DroppedExclusion,
    also_tested,
    drop_tested_exclusions,
    tested_by,
)
from masterba.llm import LLM, LLMResult
from masterba.llm.base import mark_stable
from masterba.models import BasicDesignItem
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage
from masterba.models.ids import ItemRef

PROMPT_PATH = REPO_ROOT / "agents" / "unit-test-design.md"
TOOL_NAME = "submit_unit_tests"
PATCH_TOOL_NAME = "submit_unit_tests_patch"
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write every precondition, input, step, expected result, reason and question "
    "in Japanese (日本語).",
    DocLanguage.EN: "Write every precondition, input, step, expected result, reason and question "
    "in English.",
}


class UnitTestDraft(FrozenModel):
    ut_cases: list[DraftTestCase] = Field(default_factory=list)
    exclusions: list[DraftExclusion] = Field(default_factory=list)
    questions: list[DesignQuestion] = Field(default_factory=list)


class UnitTestPatch(FrozenModel):
    """A revision (spec 38): changed, added and removed cases; None keeps a list as it was."""

    replace: list[CaseReplacement] = Field(default_factory=list)
    add_ut: list[DraftTestCase] = Field(default_factory=list)
    remove: list[ItemRef] = Field(default_factory=list)
    exclusions: list[DraftExclusion] | None = None
    questions: list[DesignQuestion] | None = None


def apply_unit_patch(
    previous: UnitTestDraft, patch: UnitTestPatch, ut_doc_id: str
) -> UnitTestDraft:
    """`previous` with `patch` applied."""
    return UnitTestDraft(
        ut_cases=apply_items(
            previous.ut_cases,
            ut_doc_id,
            [(r.ref, r.case) for r in patch.replace],
            patch.remove,
            patch.add_ut,
        ),
        exclusions=keep(patch.exclusions, previous.exclusions),
        questions=keep(patch.questions, previous.questions),
    )


def unit_cases_view(draft: UnitTestDraft, ut_doc_id: str) -> str:
    """Numbered view of the UT document with the refs the cases get on commit."""
    lines: list[str] = []
    for number, case in enumerate(draft.ut_cases, start=1):
        steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
        lines.append(
            f"{ut_doc_id}#item.{number} [UT] verifies {', '.join(case.verifies)} | "
            f"precondition: {case.precondition} | input: {case.input} | steps: {steps} | "
            f"expected: {case.expected}"
        )
    if draft.exclusions:
        lines.append("Items left without a test case:")
        lines.extend(f"- {e.item_ref}: {e.reason}" for e in draft.exclusions)
    if draft.questions:
        lines.append("Questions the tester asked the designer:")
        lines.extend(f"- {q.ref}: {q.question}" for q in draft.questions)
    return "\n".join(lines)


def tidy_unit_test_draft(draft: UnitTestDraft) -> tuple[UnitTestDraft, list[DroppedExclusion]]:
    """Drop every exclusion of an item that a UT case verifies (no model call)."""
    kept, dropped = drop_tested_exclusions(draft.exclusions, tested_by([("UT", draft.ut_cases)]))
    if not dropped:
        return draft, []
    return draft.model_copy(update={"exclusions": kept}), dropped


def validate_unit_test_draft(
    draft: UnitTestDraft,
    detail: DetailDesignDraft,
    detail_doc_id: str,
    language: DocLanguage | None = None,
) -> list[str]:
    """Deterministic gate: refs resolve, steps are real, every detail item is tested or excluded."""
    detail_set = set(detail_refs(detail, detail_doc_id))
    errors: list[str] = []
    tested: dict[str, list[str]] = {}
    for index, case in enumerate(draft.ut_cases, start=1):
        for ref in case.verifies:
            if ref not in detail_set:
                errors.append(f"UT case {index}: {ref} is not a detail design item")
            tested.setdefault(ref, []).append(f"UT case {index}")
        if language is not None:
            for text in (case.precondition, case.input, case.expected, *case.steps):
                if text and (problem := language_problem(text, language)):
                    errors.append(f"UT case {index}: text {problem}")
                    break
    excluded: set[str] = set()
    for index, exclusion in enumerate(draft.exclusions, start=1):
        if exclusion.item_ref not in detail_set:
            errors.append(f"exclusion {index}: {exclusion.item_ref} is not a detail design item")
        if covered := tested.get(exclusion.item_ref):
            errors.append(also_tested(index, exclusion.item_ref, covered))
        if language is not None and (problem := language_problem(exclusion.reason, language)):
            errors.append(f"exclusion {index}: reason {problem}")
        excluded.add(exclusion.item_ref)
    for index, question in enumerate(draft.questions, start=1):
        if question.ref not in detail_set:
            errors.append(f"question {index}: {question.ref} is not a detail design item")
    untested = sorted(detail_set - tested.keys() - excluded)
    if untested:
        errors.append(f"detail items with no UT case and no exclusion: {', '.join(untested)}")
    return errors


def system_prompt_for(language: DocLanguage, base: str | None = None) -> str:
    text = base if base is not None else load_system_prompt(PROMPT_PATH)
    return f"{text}\n\n## Output language\n\n{_LANGUAGE_INSTRUCTION[language]}"


def write_unit_tests(
    llm: LLM,
    detail: DetailDesignDraft,
    basic_items: Sequence[BasicDesignItem],
    language: DocLanguage,
    previous: UnitTestDraft | None,
    feedback: Sequence[str],
    detail_doc_id: str,
    ut_doc_id: str,
    system_prompt: str | None = None,
    *,
    references: str = "",
    patch: bool = False,
    design_before: DetailDesignDraft | None = None,
) -> LLMResult[UnitTestDraft]:
    """One tester call: first unit tests, or a revision with the pending feedback.

    `design_before` is the detail design the previous tests were written against (spec 43).
    """
    detail_text = detail_view(detail, detail_doc_id)
    tests_text = unit_cases_view(previous, ut_doc_id) if previous is not None else ""
    if previous is not None and patch and design_before is not None:
        cases = [
            (f"{ut_doc_id}#item.{n}", case.verifies)
            for n, case in enumerate(previous.ut_cases, start=1)
        ]
        design_keep, test_keep = tester_focus(
            feedback,
            detail_view(design_before, detail_doc_id),
            detail_text,
            detail_doc_id,
            cases,
            (ut_doc_id,),
        )
        detail_text = maybe_focus(detail_text, design_keep)
        tests_text = maybe_focus(tests_text, test_keep)
    # spec 71: the Basic Design stays the same; the detail design and the block may change
    user = mark_stable(
        f"<basic_design>\n{basic_view(basic_items)}\n</basic_design>",
        f"<detail_design>\n{detail_text}\n</detail_design>",
    )
    if references:  # the Reference_Block (spec 12); empty keeps the prompt unchanged
        user += f"\n\n{references}"
    if previous is not None:
        listing = "\n".join(f"- {f}" for f in feedback)
        user += (
            f"\n\n<previous_tests>\n{tests_text}\n"
            f"</previous_tests>\n\nThe previous tests were sent back for these reasons:\n"
            f"{listing}\n{PATCH_INSTRUCTION if patch else 'Return corrected, complete tests.'}"
        )
    system = system_prompt_for(language, system_prompt)
    if previous is not None and patch:
        before = previous
        return run_patch(
            lambda: llm.generate(
                system=system, user=user, output=UnitTestPatch, tool_name=PATCH_TOOL_NAME
            ),
            lambda p: apply_unit_patch(before, p, ut_doc_id),
        )
    return llm.generate(system=system, user=user, output=UnitTestDraft, tool_name=TOOL_NAME)
