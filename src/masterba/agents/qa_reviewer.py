"""qa-reviewer-agent: one stage-neutral reviewer, driven by a checklist file (spec 04 section 4).

The model returns issues only. The verdict is computed from them (`QaReport.passed`), so a
report that contradicts itself cannot exist. Only the checklist differs between stages.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.llm import LLM, LLMOutputError
from masterba.llm.base import STABLE_END
from masterba.models import QuestionDraft
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage, DocType, QuestionOrigin
from masterba.models.ids import ChunkRef, ItemRef

PROMPT_PATH = REPO_ROOT / "agents" / "qa-reviewer.md"
CHECKLIST_DIR = REPO_ROOT / "skills" / "qa-review" / "checklists"
TOOL_NAME = "submit_qa_report"
MAX_ATTEMPTS = 2
Severity = Literal["blocking", "advisory"]
QuestionKey = tuple[str, str | None]
_RANK = {"advisory": 0, "blocking": 1}
_LANGUAGE_INSTRUCTION = {
    DocLanguage.JA: "Write the `message` of every issue in Japanese (日本語).",
    DocLanguage.EN: "Write the `message` of every issue in English.",
}


class Check(FrozenModel):
    id: str = Field(min_length=1)
    severity: Severity
    text: str = Field(min_length=1)
    requires_reference: bool = False
    # Spec 35: false for checks about test detail, which the customer does not decide.
    may_ask_customer: bool = True
    # Spec 39: a late blocking issue of this check stays blocking (coverage, contradiction).
    keeps_blocking: bool = False
    # Spec 52: asks for what a whole document holds, so a review of changed items leaves it out.
    whole_draft: bool = False


class Checklist(FrozenModel):
    stage: str = Field(min_length=1)
    checks: list[Check] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [c.id for c in self.checks]
        if len(ids) != len(set(ids)):
            raise ValueError("checklist ids must be unique")
        return self


class QaIssue(FrozenModel):
    checklist_id: str = Field(min_length=1)
    severity: Severity
    ref: ItemRef | None = None
    message: str = Field(min_length=1)
    action_required: str | None = None
    customer_question: bool = False
    chunk_refs: list[ChunkRef] = Field(default_factory=list)


class QaReport(FrozenModel):
    # Required (spec 51 section 2): an answer without it is unusable, not a pass.
    issues: list[QaIssue]

    @property
    def passed(self) -> bool:
        return not any(i.severity == "blocking" for i in self.issues)


class QaOutputInvalidError(Exception):
    """The reviewer's report was unusable even after one retry."""

    def __init__(self, errors: list[str], input_tokens: int = 0, output_tokens: int = 0) -> None:
        super().__init__("qa output invalid: " + "; ".join(errors))
        self.errors = errors
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class QaReview:
    report: QaReport
    input_tokens: int
    output_tokens: int
    attempts: int
    notes: tuple[str, ...] = ()
    customer_questions: tuple[str, ...] = ()
    question_drafts: tuple[QuestionDraft, ...] = ()
    blocking_questions: tuple[QuestionDraft, ...] = ()
    # Spec 35: the (checklist id, ref) of each question above, in the same order.
    question_keys: tuple[QuestionKey, ...] = ()
    blocking_keys: tuple[QuestionKey, ...] = ()


def checklist_path(stage: DocType | str) -> Path:
    """Checklist file of a document type, or of a named checklist such as ``"tests"``."""
    stem = stage.value.lower() if isinstance(stage, DocType) else stage
    return CHECKLIST_DIR / f"{stem}.toml"


def load_checklist(path: Path) -> Checklist:
    return Checklist.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))


def validate_report(
    report: QaReport, checklist: Checklist, item_counts: Mapping[str, int]
) -> list[str]:
    known = {c.id for c in checklist.checks}
    errors: list[str] = []
    for index, issue in enumerate(report.issues, start=1):
        if issue.checklist_id not in known:
            errors.append(f"issue {index}: unknown checklist_id {issue.checklist_id!r}")
        if issue.ref is not None:
            head, _, number = issue.ref.partition("#item.")
            if not 1 <= int(number) <= item_counts.get(head, 0):
                errors.append(f"issue {index}: ref {issue.ref} is not an item of the draft")
    return errors


def cap_severity(report: QaReport, checklist: Checklist) -> QaReport:
    """The model may downgrade a check's severity, never raise it."""
    ceiling = {c.id: c.severity for c in checklist.checks}
    issues = [
        i
        if _RANK[i.severity] <= _RANK[ceiling[i.checklist_id]]
        else i.model_copy(update={"severity": ceiling[i.checklist_id]})
        for i in report.issues
    ]
    return QaReport(issues=issues)


def drop_forbidden_questions(report: QaReport, checklist: Checklist) -> tuple[QaReport, list[str]]:
    """A check that may not ask the customer turns its questions into plain issues (spec 35 1.2)."""
    allowed = {c.id: c.may_ask_customer for c in checklist.checks}
    issues: list[QaIssue] = []
    notes: list[str] = []
    for issue in report.issues:
        if issue.customer_question and not allowed.get(issue.checklist_id, True):
            issues.append(issue.model_copy(update={"customer_question": False}))
            notes.append(
                f"[{issue.checklist_id}] {issue.ref or 'document'}: "
                "not a customer question (the tester decides test detail)"
            )
        else:
            issues.append(issue)
    return QaReport(issues=issues), notes


def _downgrade_reason(issue: QaIssue) -> str | None:
    if issue.severity != "blocking":
        return None
    if issue.customer_question:
        return "customer question"
    if not (issue.action_required or "").strip():
        return "no action required"
    return None


def normalise_report(report: QaReport) -> tuple[QaReport, list[str], list[str]]:
    """Blocking means "change this": downgrade issues that name no change (spec 11 section 1.3).

    Returns the report, one note per downgrade and the customer questions it found.
    """
    issues: list[QaIssue] = []
    notes: list[str] = []
    questions: list[str] = []
    for issue in report.issues:
        reason = _downgrade_reason(issue)
        if issue.customer_question:
            questions.append(f"{issue.ref or 'document'}: {issue.message}")
        if reason is None:
            issues.append(issue)
            continue
        issues.append(issue.model_copy(update={"severity": "advisory"}))
        notes.append(f"[{issue.checklist_id}] {issue.ref or 'document'}: downgraded ({reason})")
    return QaReport(issues=issues), notes, questions


def active_checks(checklist: Checklist, with_reference: bool) -> Checklist:
    """Without a knowledge block the `requires_reference` checks do not exist (Req. 11.3)."""
    if with_reference:
        return checklist
    return checklist.model_copy(
        update={"checks": [c for c in checklist.checks if not c.requires_reference]}
    )


def revision_checks(checklist: Checklist) -> Checklist:
    """The checks that apply to the changed items of a stored document (spec 52)."""
    return checklist.model_copy(
        update={"checks": [c for c in checklist.checks if not c.whole_draft]}
    )


def system_prompt_for(
    checklist: Checklist,
    language: DocLanguage,
    base: str | None = None,
    *,
    with_reference: bool = False,
) -> str:
    text = base if base is not None else load_system_prompt(PROMPT_PATH)
    shown = active_checks(checklist, with_reference)
    checks = "\n".join(f"- {c.id} ({c.severity}): {c.text}" for c in shown.checks)
    return (
        f"{text}\n\n## Checklist for the {checklist.stage} stage\n\n{checks}\n\n"
        f"## Output language\n\n{_LANGUAGE_INSTRUCTION[language]}"
    )


def normalise_contradictions(
    report: QaReport, check_ids: frozenset[str], reference_refs: frozenset[str]
) -> tuple[QaReport, list[str]]:
    """A blocking contradiction must cite a passage of the block, else it becomes advisory."""
    issues: list[QaIssue] = []
    notes: list[str] = []
    for issue in report.issues:
        cited = set(issue.chunk_refs) & reference_refs
        if issue.severity != "blocking" or issue.checklist_id not in check_ids or cited:
            issues.append(issue)
            continue
        issues.append(issue.model_copy(update={"severity": "advisory"}))
        refs = ", ".join(issue.chunk_refs) or "none"
        notes.append(
            f"[{issue.checklist_id}] {issue.ref or 'document'}: downgraded "
            f"(no cited passage in the block: {refs})"
        )
    return QaReport(issues=issues), notes


def _user_message(
    upstream: str,
    draft_view: str,
    errors: list[str],
    references: str = "",
    changing: str = "",
) -> str:
    """The review request; what stays the same over the rounds comes first (spec 71).

    `upstream` and, when nothing of the upstream changes, the block stay the same; `changing` is
    the part of the upstream that may change between rounds (the design the tests are read
    against), and the block that is looked up with it changes along with it.
    """
    if changing:
        message = f"<upstream>\n{upstream}\n\n{STABLE_END}\n\n{changing}\n</upstream>"
        if references:
            message += f"\n\n{references}"
    else:
        message = f"<upstream>\n{upstream}\n</upstream>"
        if references:
            message += f"\n\n{references}"
        message += f"\n\n{STABLE_END}"
    message += f"\n\n<draft>\n{draft_view}\n</draft>"
    if errors:
        listing = "\n".join(f"- {e}" for e in errors)
        message += f"\n\nYour previous report was unusable:\n{listing}\nReturn a corrected report."
    return message


def review(
    llm: LLM,
    *,
    checklist: Checklist,
    item_counts: Mapping[str, int],
    upstream: str,
    draft_view: str,
    language: DocLanguage,
    system_prompt: str | None = None,
    references: str = "",
    reference_refs: frozenset[str] = frozenset(),
    changing_upstream: str = "",
) -> QaReview:
    """Review a draft against a checklist; one retry on an unusable report.

    `references` is the writer's Reference_Block; empty means no knowledge base check.
    `changing_upstream` is the part of the upstream that may change between rounds (spec 71).
    """
    with_reference = bool(references)
    checklist = active_checks(checklist, with_reference)
    system = system_prompt_for(checklist, language, system_prompt, with_reference=with_reference)
    kb_checks = frozenset(c.id for c in checklist.checks if c.requires_reference)
    errors: list[str] = []
    tokens_in = tokens_out = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            result = llm.generate(
                system=system,
                user=_user_message(upstream, draft_view, errors, references, changing_upstream),
                output=QaReport,
                tool_name=TOOL_NAME,
            )
        except (LLMOutputError, ValidationError) as exc:
            if isinstance(exc, LLMOutputError):  # it was paid for all the same
                tokens_in += exc.input_tokens
                tokens_out += exc.output_tokens
            errors = [str(exc)]
            continue
        tokens_in += result.input_tokens
        tokens_out += result.output_tokens
        errors = validate_report(result.value, checklist, item_counts)
        if not errors:
            capped, asked_notes = drop_forbidden_questions(
                cap_severity(result.value, checklist), checklist
            )
            blocking_questions = tuple(
                QuestionDraft(
                    origin=QuestionOrigin.QA_BLOCKER,
                    refs=[issue.ref] if issue.ref else [],
                    text=f"{issue.checklist_id}: {issue.message}",
                )
                for issue in capped.issues
                if issue.customer_question and issue.severity == "blocking"
            )
            report, notes, questions = normalise_report(capped)
            report, kb_notes = normalise_contradictions(report, kb_checks, reference_refs)
            notes = [*asked_notes, *notes, *kb_notes]
            drafts = tuple(
                QuestionDraft(
                    origin=QuestionOrigin.QA_BLOCKER
                    if i.customer_question and i.severity == "blocking"
                    else QuestionOrigin.AGENT,
                    refs=[i.ref] if i.ref else [],
                    text=f"{i.checklist_id}: {i.message}" if i.customer_question else i.message,
                )
                for i in capped.issues
                if i.customer_question
            )
            return QaReview(
                report,
                tokens_in,
                tokens_out,
                attempt,
                tuple(notes),
                tuple(questions),
                drafts,
                blocking_questions,
                tuple((i.checklist_id, i.ref) for i in capped.issues if i.customer_question),
                tuple(
                    (i.checklist_id, i.ref)
                    for i in capped.issues
                    if i.customer_question and i.severity == "blocking"
                ),
            )
    raise QaOutputInvalidError(errors, tokens_in, tokens_out)
