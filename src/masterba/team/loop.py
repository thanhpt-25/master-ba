"""The writer-reviewer loop (spec 04 section 3), shared by the BRD and SRS stages."""

from collections.abc import Callable, Sequence
from typing import TypeVar

from pydantic import BaseModel

from masterba.agents.qa_reviewer import QaIssue, QaOutputInvalidError, QaReview
from masterba.guard.scrub import scrub
from masterba.llm import LLMConfigError, LLMError, LLMOutputError, LLMResult
from masterba.models import QuestionDraft
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import Team

D = TypeVar("D", bound=BaseModel)


def format_issue(issue: QaIssue) -> str:
    fix = issue.action_required
    action = f" Fix: {fix}" if fix and fix != issue.message else ""
    return f"[{issue.checklist_id}] {issue.ref or 'document'}: {issue.message}{action}"


def request_failed(role: str, error: LLMError) -> str:
    """Escalation reason for a model request that failed (spec 11 section 1.6)."""
    return f"model request failed in {role}: {scrub(' '.join(str(error).split()))[:600]}"


def unusable_answer(error: LLMOutputError) -> str:
    """Feedback for a model answer that does not fit its schema (spec 11 section 1.6)."""
    return f"the last answer could not be used: {scrub(' '.join(str(error).split()))[:600]}"


def run_writer_review(
    team: Team,
    *,
    write: Callable[[D | None, Sequence[str]], LLMResult[D]],
    gate: Callable[[D], list[str]],
    review: Callable[[D], QaReview],
    start: D | None = None,
    start_feedback: Sequence[str] = (),
    writer_questions: Callable[[D], Sequence[QuestionDraft]] | None = None,
) -> D | None:
    """Return the accepted draft, or None after escalating (reasons are in `team.escalations`).

    `start` and `start_feedback` come from a checkpoint when a run resumes (spec 11 section 3).
    """
    draft: D | None = start
    feedback: list[str] = list(start_feedback)
    previous_task: str | None = None
    open_blocking = 0
    previous_blocking: set[tuple[str, str | None]] | None = None

    def stop(reasons: list[str]) -> None:
        team.issues_resolved = max(team.issues_raised - open_blocking, 0)
        team.escalate([*reasons, *feedback])

    while True:
        if team.rounds >= team.max_rounds:
            stop([f"max rounds reached ({team.max_rounds})"])
            return None
        if team.budget_exhausted():
            stop([f"token budget exhausted ({team.tokens_used}/{team.token_budget})"])
            return None
        if reason := team.stall.would_exceed("writer", team.tokens_used, team.token_budget):
            stop([reason])
            return None
        team.begin_round()
        title = "Draft" if team.rounds == 1 else f"Revise (round {team.rounds})"
        draft_task = team.add_task(title, "writer", (previous_task,) if previous_task else ())
        team.set_status(draft_task, TaskStatus.IN_PROGRESS)
        try:
            written = write(draft, feedback)
        except LLMOutputError as exc:
            team.charge(exc.input_tokens + exc.output_tokens)
            team.stall.spent("writer", exc.input_tokens + exc.output_tokens)
            message = unusable_answer(exc)
            team.post("gate", "writer", MessageType.FEEDBACK, None, message)
            feedback = feedback if message in feedback else [*feedback, message]
            team.set_status(draft_task, TaskStatus.DONE)
            previous_task = draft_task
            if reason := team.stall.gate("writer", 1):
                stop([reason])
                return None
            continue
        except LLMConfigError:
            raise
        except LLMError as exc:
            stop([request_failed("writer", exc)])
            return None
        team.charge(written.input_tokens + written.output_tokens)
        team.stall.spent("writer", written.input_tokens + written.output_tokens)
        draft = written.value
        team.write("writer", "draft", draft)
        team.set_status(draft_task, TaskStatus.DONE)
        previous_task = draft_task

        errors = gate(draft)
        if errors:
            for error in errors:
                team.post("gate", "writer", MessageType.FEEDBACK, None, error)
            feedback = errors
            if reason := team.stall.gate("writer", len(errors)):
                stop([reason])
                return None
            continue
        team.stall.gate("writer", 0)
        if writer_questions is not None:
            team.offer_questions("writer", writer_questions(draft), replace=True)
        team.save_checkpoint({"draft": draft}, {"writer": []})

        if team.budget_exhausted():
            feedback = []
            stop([f"token budget exhausted ({team.tokens_used}/{team.token_budget})"])
            return None
        if reason := team.stall.would_exceed("qa", team.tokens_used, team.token_budget):
            feedback = []
            stop([reason])
            return None
        review_task = team.add_task(f"Review (round {team.rounds})", "qa", (draft_task,))
        team.set_status(review_task, TaskStatus.IN_PROGRESS)
        try:
            outcome = review(draft)
        except QaOutputInvalidError as exc:
            team.charge(exc.input_tokens + exc.output_tokens)
            feedback = []
            stop([f"qa output invalid: {'; '.join(exc.errors)}"])
            return None
        except LLMConfigError:
            raise
        except LLMError as exc:
            feedback = []
            stop([request_failed("qa", exc)])
            return None
        team.charge(outcome.input_tokens + outcome.output_tokens)
        team.stall.spent("qa", outcome.input_tokens + outcome.output_tokens)
        outcome = team.limit_questions(outcome)
        team.write("qa", "qa-report", outcome.report)
        team.set_status(review_task, TaskStatus.DONE)
        previous_task = review_task

        issues, limited = team.settle("draft", outcome.report.issues)
        blocking = [i for i in issues if i.severity == "blocking"]
        for issue in issues:
            team.post("qa", "writer", MessageType.FEEDBACK, issue.ref, format_issue(issue))
            if issue.severity == "advisory":
                team.advisory.append(format_issue(issue))
        team.note_review("writer", [*outcome.notes, *limited], outcome.customer_questions)
        team.offer_questions("qa", outcome.question_drafts, replace=True)
        team.hold_objection("writer", blocking)
        team.issues_raised += len(blocking)
        open_blocking = len(blocking)
        if outcome.blocking_questions and not blocking:
            # Spec 35 section 1.4: with issues the writer can fix, the round goes on first.
            team.waiting_for_input = True
            team.escalate(
                [
                    "waiting for customer input: "
                    + "; ".join(question.text for question in outcome.blocking_questions)
                ]
            )
            feedback = ["Revise the impacted requirements using the confirmed customer answers."]
            team.save_checkpoint({"draft": draft}, {"writer": feedback})
            return None
        if not blocking:
            team.issues_resolved = team.issues_raised
            return draft
        feedback = [format_issue(i) for i in blocking]
        team.save_checkpoint({"draft": draft}, {"writer": feedback})
        current_blocking = {(issue.checklist_id, issue.ref) for issue in blocking}
        if previous_blocking == current_blocking:
            team.escalate(["no progress: the same QA blockers remained after a targeted revision"])
            return None
        previous_blocking = current_blocking
        if reason := team.stall.reviewed("draft", len(blocking)):
            team.escalate([reason])
            return None
