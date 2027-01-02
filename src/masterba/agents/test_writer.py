"""basic-test-design-agent: design + SRS -> IT and ST test drafts (spec 05 sections 2 and 4)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import Field, field_validator

from masterba.agents.design_writer import (
    BasicDesignDraft,
    design_refs,
    design_view,
    srs_view,
)
from masterba.agents.focus import maybe_focus, tester_focus
from masterba.agents.patch import PATCH_INSTRUCTION, apply_items, keep, route, run_patch
from masterba.agents.requirements_analyst import (
    REPO_ROOT,
    language_problem,
    load_system_prompt,
)
from masterba.llm import LLM, LLMResult
from masterba.llm.base import mark_stable
from masterba.models import QuestionDraft, SrsItem
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage
from masterba.models.ids import ItemRef
from masterba.models.knowledge import KbCitation

PROMPT_PATH = REPO_ROOT / "agents" / "basic-test-design.md"
PATCH_TOOL_NAME = "submit_tests_patch"
TOOL_NAME = "submit_tests"
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write every precondition, input, step, expected result, reason and question "
    "in Japanese (日本語).",
    DocLanguage.EN: "Write every precondition, input, step, expected result, reason and question "
    "in English.",
}


class DraftTestCase(FrozenModel):
    precondition: str
    input: str
    steps: list[str] = Field(min_length=1)
    expected: str = Field(min_length=1)
    verifies: list[ItemRef] = Field(min_length=1)
    kb_citations: list[KbCitation] = Field(default_factory=list)

    @field_validator("steps")
    @classmethod
    def _no_blank_step(cls, steps: list[str]) -> list[str]:
        if any(not step.strip() for step in steps):
            raise ValueError("steps must not be blank")
        return steps


class DraftExclusion(FrozenModel):
    item_ref: ItemRef
    reason: str = Field(min_length=1)


class DesignQuestion(FrozenModel):
    ref: ItemRef
    question: str = Field(min_length=1)


class TestDraft(FrozenModel):
    __test__ = False  # not a pytest class

    it_cases: list[DraftTestCase] = Field(default_factory=list)
    st_cases: list[DraftTestCase] = Field(default_factory=list)
    exclusions: list[DraftExclusion] = Field(default_factory=list)
    questions: list[DesignQuestion] = Field(default_factory=list)


class CaseReplacement(FrozenModel):
    ref: ItemRef
    case: DraftTestCase


class TestPatch(FrozenModel):
    """A revision (spec 38): changed, added and removed cases; None keeps a list as it was."""

    __test__ = False  # not a pytest class

    replace: list[CaseReplacement] = Field(default_factory=list)
    add_it: list[DraftTestCase] = Field(default_factory=list)
    add_st: list[DraftTestCase] = Field(default_factory=list)
    remove: list[ItemRef] = Field(default_factory=list)
    exclusions: list[DraftExclusion] | None = None
    questions: list[DesignQuestion] | None = None


def apply_test_patch(
    previous: TestDraft, patch: TestPatch, it_doc_id: str, st_doc_id: str
) -> TestDraft:
    """`previous` with `patch` applied; refs are routed to IT or ST by their document id."""
    docs = (it_doc_id, st_doc_id)
    replaced = route([(r.ref, r.case) for r in patch.replace], docs)
    removed = route([(ref, ref) for ref in patch.remove], docs)
    return TestDraft(
        it_cases=apply_items(
            previous.it_cases,
            it_doc_id,
            replaced[it_doc_id],
            [ref for ref, _ in removed[it_doc_id]],
            patch.add_it,
        ),
        st_cases=apply_items(
            previous.st_cases,
            st_doc_id,
            replaced[st_doc_id],
            [ref for ref, _ in removed[st_doc_id]],
            patch.add_st,
        ),
        exclusions=keep(patch.exclusions, previous.exclusions),
        questions=keep(patch.questions, previous.questions),
    )


def cases_view(draft: TestDraft, it_doc_id: str, st_doc_id: str) -> str:
    """Numbered view of both test documents with the refs the cases get on commit."""
    lines: list[str] = []
    for doc_id, level, cases in (
        (it_doc_id, "IT", draft.it_cases),
        (st_doc_id, "ST", draft.st_cases),
    ):
        for number, case in enumerate(cases, start=1):
            steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
            lines.append(
                f"{doc_id}#item.{number} [{level}] verifies {', '.join(case.verifies)} | "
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


def also_tested(index: int, item_ref: str, cases: list[str]) -> str:
    """Gate error for an item both excluded and tested: names the cases and both fixes."""
    return (
        f"exclusion {index}: {item_ref} is excluded but also verified by {', '.join(cases)}; "
        "remove the exclusion, or remove the item from those cases' `verifies`"
    )


@dataclass(frozen=True)
class DroppedExclusion:
    """An exclusion the gate removed because cases verify the item anyway."""

    item_ref: str
    reason: str
    cases: tuple[str, ...]


def tested_by(levels: Sequence[tuple[str, Sequence[DraftTestCase]]]) -> dict[str, list[str]]:
    """Item ref -> labels of the cases that verify it, e.g. `IT case 2`."""
    tested: dict[str, list[str]] = {}
    for level, cases in levels:
        for index, case in enumerate(cases, start=1):
            for ref in case.verifies:
                tested.setdefault(ref, []).append(f"{level} case {index}")
    return tested


def drop_tested_exclusions(
    exclusions: Sequence[DraftExclusion], tested: Mapping[str, list[str]]
) -> tuple[list[DraftExclusion], list[DroppedExclusion]]:
    """Keep the exclusions of untested items; the cases win over a contradicting exclusion.

    A tester that both tests and excludes an item has written the cases it could; the exclusion
    only says that part of the item is open. Sending the draft back for that alone made live runs
    stop without agreement, so the gate settles it and reports the reason instead.
    """
    kept: list[DraftExclusion] = []
    dropped: list[DroppedExclusion] = []
    for exclusion in exclusions:
        if cases := tested.get(exclusion.item_ref):
            if all(d.item_ref != exclusion.item_ref for d in dropped):
                dropped.append(DroppedExclusion(exclusion.item_ref, exclusion.reason, tuple(cases)))
        else:
            kept.append(exclusion)
    return kept, dropped


def tidy_test_draft(draft: TestDraft) -> tuple[TestDraft, list[DroppedExclusion]]:
    """Drop every exclusion of an item that an IT or ST case verifies (no model call)."""
    tested = tested_by([("IT", draft.it_cases), ("ST", draft.st_cases)])
    kept, dropped = drop_tested_exclusions(draft.exclusions, tested)
    if not dropped:
        return draft, []
    return draft.model_copy(update={"exclusions": kept}), dropped


def dropped_note(dropped: DroppedExclusion) -> str:
    """What the run record says about a removed exclusion."""
    return (
        f"exclusion of {dropped.item_ref} removed by the gate: it is verified by "
        f"{', '.join(dropped.cases)} (reason given: {dropped.reason})"
    )


def scope_question(dropped: DroppedExclusion, language: DocLanguage) -> QuestionDraft:
    """The open part the tester named, as a question for the customer (spec 13)."""
    reason = dropped.reason.strip().rstrip("。.")
    if language is DocLanguage.JA:
        text = (
            f"{dropped.item_ref} はテストケースで検証していますが、テスト担当は次の理由で"
            f"一部をテスト対象外と考えました：{reason}。"
            "不足している情報を示すか、現在のテスト範囲で十分かを確認してください。"
        )
    else:
        text = (
            f"{dropped.item_ref} is verified by test cases, but the tester considered part of it "
            f"untestable: {reason}. Give the missing detail, or confirm that the tested "
            "part is enough."
        )
    return QuestionDraft(refs=[dropped.item_ref], text=text)


# Spec 35 section 2: an expected result that says nothing a tester can observe (was TS-07).
EMPTY_RESULTS = (
    "正常に動作すること",
    "正常に動作する",
    "問題がないこと",
    "問題ないこと",
    "正しく表示されること",
    "エラーにならないこと",
    "期待通りであること",
    "works correctly",
    "no problem",
    "as expected",
)
_SLACK = 6  # characters around the phrase that still leave it the whole answer


def empty_result(text: str) -> bool:
    """True when the expected result is only a vague phrase, not something to observe."""
    plain = text.strip().strip("。.!").lower()
    return any(p in plain and len(plain) <= len(p) + _SLACK for p in EMPTY_RESULTS)


def validate_test_draft(
    draft: TestDraft,
    design: BasicDesignDraft,
    srs_items: Sequence[SrsItem],
    design_doc_id: str,
    language: DocLanguage | None = None,
) -> list[str]:
    """Deterministic gate: refs resolve, steps are real, every item is tested or excluded."""
    design_set = set(design_refs(design, design_doc_id))
    srs_set = {i.item_id for i in srs_items}
    errors: list[str] = []
    it_tested: dict[str, list[str]] = {}
    st_tested: dict[str, list[str]] = {}
    for level, cases, valid, tested in (
        ("IT", draft.it_cases, design_set, it_tested),
        ("ST", draft.st_cases, srs_set, st_tested),
    ):
        for index, case in enumerate(cases, start=1):
            for ref in case.verifies:
                if ref not in valid:
                    kind = "a design item" if level == "IT" else "an active SRS item"
                    errors.append(f"{level} case {index}: {ref} is not {kind}")
                tested.setdefault(ref, []).append(f"{level} case {index}")
            if empty_result(case.expected):
                errors.append(
                    f"{level} case {index}: the expected result names nothing a tester observes "
                    "(a screen, message, value or record); state what is observed"
                )
            if language is not None:
                for text in (case.precondition, case.input, case.expected, *case.steps):
                    if text and (problem := language_problem(text, language)):
                        errors.append(f"{level} case {index}: text {problem}")
                        break
    excluded: set[str] = set()
    for index, exclusion in enumerate(draft.exclusions, start=1):
        if exclusion.item_ref not in design_set | srs_set:
            errors.append(f"exclusion {index}: {exclusion.item_ref} is not a design or SRS item")
        if covered := [
            *it_tested.get(exclusion.item_ref, []),
            *st_tested.get(exclusion.item_ref, []),
        ]:
            errors.append(also_tested(index, exclusion.item_ref, covered))
        if language is not None and (problem := language_problem(exclusion.reason, language)):
            errors.append(f"exclusion {index}: reason {problem}")
        excluded.add(exclusion.item_ref)
    for index, question in enumerate(draft.questions, start=1):
        if question.ref not in design_set:
            errors.append(f"question {index}: {question.ref} is not a design item")
    untested_design = sorted(design_set - it_tested.keys() - excluded)
    if untested_design:
        errors.append(
            f"design items with no IT case and no exclusion: {', '.join(untested_design)}"
        )
    untested_srs = sorted(srs_set - st_tested.keys() - excluded)
    if untested_srs:
        errors.append(f"SRS items with no ST case and no exclusion: {', '.join(untested_srs)}")
    return errors


def system_prompt_for(language: DocLanguage, base: str | None = None) -> str:
    text = base if base is not None else load_system_prompt(PROMPT_PATH)
    return f"{text}\n\n## Output language\n\n{_LANGUAGE_INSTRUCTION[language]}"


def write_tests(
    llm: LLM,
    design: BasicDesignDraft,
    srs_items: Sequence[SrsItem],
    language: DocLanguage,
    previous: TestDraft | None,
    feedback: Sequence[str],
    design_doc_id: str,
    it_doc_id: str,
    st_doc_id: str,
    system_prompt: str | None = None,
    *,
    references: str = "",
    patch: bool = False,
    design_before: BasicDesignDraft | None = None,
) -> LLMResult[TestDraft]:
    """One tester call: first tests, or a revision with the pending feedback.

    `design_before` is the design the previous tests were written against (spec 43).
    """
    design_text = design_view(design, design_doc_id)
    tests_text = cases_view(previous, it_doc_id, st_doc_id) if previous is not None else ""
    if previous is not None and patch and design_before is not None:
        cases = [
            (f"{doc}#item.{n}", case.verifies)
            for doc, level in ((it_doc_id, previous.it_cases), (st_doc_id, previous.st_cases))
            for n, case in enumerate(level, start=1)
        ]
        design_keep, test_keep = tester_focus(
            feedback,
            design_view(design_before, design_doc_id),
            design_text,
            design_doc_id,
            cases,
            (it_doc_id, st_doc_id),
        )
        design_text = maybe_focus(design_text, design_keep)
        tests_text = maybe_focus(tests_text, test_keep)
    # spec 71: the SRS stays the same; the design and the block may change with every round
    user = mark_stable(
        f"<srs>\n{srs_view(srs_items)}\n</srs>", f"<design>\n{design_text}\n</design>"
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
                system=system, user=user, output=TestPatch, tool_name=PATCH_TOOL_NAME
            ),
            lambda p: apply_test_patch(before, p, it_doc_id, st_doc_id),
        )
    return llm.generate(system=system, user=user, output=TestDraft, tool_name=TOOL_NAME)
