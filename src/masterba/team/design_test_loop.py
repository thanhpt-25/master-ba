"""The designer-tester-QA loop (spec 05 section 3).

One *cycle* (= one round) lets the designer and tester do what is pending, runs the gates and then
asks QA. Inside a cycle the tester may question the designer, at most `MAX_EXCHANGES` times.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeVar

from pydantic import BaseModel

from masterba.agents.qa_reviewer import QaIssue, QaOutputInvalidError, QaReview
from masterba.llm import LLMConfigError, LLMError, LLMOutputError, LLMResult
from masterba.models import QuestionDraft
from masterba.team.loop import format_issue, request_failed, unusable_answer
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import Team

D = TypeVar("D", bound=BaseModel)
T = TypeVar("T", bound=BaseModel)
MAX_EXCHANGES = 2
TIDY_SOURCE = "tester-scope"  # question source of the clean-up hook (see `Tidied`)


@dataclass(frozen=True)
class Question:
    ref: str
    text: str


@dataclass(frozen=True)
class Answer:
    ref: str
    text: str


@dataclass(frozen=True)
class Tidied(Generic[T]):
    """A test draft after the deterministic clean-up, with what it changed."""

    tests: T
    notes: tuple[str, ...] = ()
    questions: tuple[QuestionDraft, ...] = ()


@dataclass(frozen=True)
class TidiedDesign(Generic[D]):
    """A design draft after dropping its invalid optional parts (spec 36), with a note each."""

    design: D
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DesignTestHooks(Generic[D, T]):
    """What the loop needs from the agents; keeps the loop independent of their models."""

    write_design: Callable[[D | None, Sequence[str]], LLMResult[D]]
    write_tests: Callable[[D, T | None, Sequence[str]], LLMResult[T]]
    gate_design: Callable[[D], list[str]]
    gate_tests: Callable[[D, T], list[str]]
    questions: Callable[[T], list[Question]]
    answers: Callable[[D], list[Answer]]
    review_design: Callable[[D], QaReview]
    review_tests: Callable[[D, T], QaReview]
    # Settles contradictions in a test draft before its gate instead of sending it back.
    tidy_tests: Callable[[T], Tidied[T]] | None = None
    tidy_design: Callable[[D], TidiedDesign[D]] | None = None


@dataclass(frozen=True)
class DesignTestStart(Generic[D, T]):
    """Where a resumed run picks up (spec 11 section 3): drafts and feedback from a checkpoint."""

    design: D | None
    tests: T | None
    to_designer: tuple[str, ...] = ()
    to_tester: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()


@dataclass(frozen=True)
class DesignTestResult(Generic[D, T]):
    design: D
    tests: T
    unresolved: tuple[str, ...] = ()


class _Next(Enum):
    ESCALATED = "escalated"
    WAITING_FOR_INPUT = "waiting_for_input"
    END_CYCLE = "end_cycle"
    READY = "ready"


class _Loop(Generic[D, T]):
    def __init__(
        self, team: Team, hooks: DesignTestHooks[D, T], start: DesignTestStart[D, T] | None
    ) -> None:
        self.team = team
        self.hooks = hooks
        self.design: D | None = start.design if start else None
        self.tests: T | None = start.tests if start else None
        self.to_designer: list[str] = list(start.to_designer) if start else []
        self.to_tester: list[str] = list(start.to_tester) if start else []
        self.open_blocking = 0
        self.answered: set[str] = set()
        self.unresolved: list[str] = list(start.unresolved) if start else []
        self.last_task: str | None = None
        self.input_questions: dict[str, list[QuestionDraft]] = {}
        self.previous_blocking: dict[str, set[tuple[str, str | None]]] | None = (
            {name: set(team.blocking_seen.get(name, set())) for name in ("design", "tests")}
            if start and team.blocking_seen
            else None
        )

    def _checkpoint(self) -> None:
        self.team.save_checkpoint(
            {"design": self.design, "tests": self.tests},
            {
                "designer": self.to_designer,
                "tester": self.to_tester,
                "unresolved": self.unresolved,
            },
        )

    # -- helpers -------------------------------------------------------------------------------
    def _stop(self, reasons: list[str]) -> _Next:
        team = self.team
        team.issues_resolved = max(team.issues_raised - self.open_blocking, 0)
        team.escalate([*reasons, *self.to_designer, *self.to_tester])
        return _Next.ESCALATED

    def _out_of_budget(self, role: str | None = None) -> bool:
        team = self.team
        if team.budget_exhausted():
            self._stop([f"token budget exhausted ({team.tokens_used}/{team.token_budget})"])
            return True
        if role is not None and (
            reason := team.stall.would_exceed(role, team.tokens_used, team.token_budget)
        ):
            self._stop([reason])
            return True
        return False

    def _gate_stalled(self, role: str, errors: int) -> bool:
        """Spec 37: escalate when a role's gate keeps failing without fewer errors."""
        if reason := self.team.stall.gate(role, errors):
            self._stop([reason])
            return True
        return False

    def _task(self, title: str, owner: str) -> str:
        deps = (self.last_task,) if self.last_task else ()
        task = self.team.add_task(title, owner, deps)
        self.team.set_status(task, TaskStatus.IN_PROGRESS)
        return task

    def _done(self, task: str) -> None:
        self.team.set_status(task, TaskStatus.DONE)
        self.last_task = task

    def _gate_failed(self, errors: list[str], to: str) -> None:
        for error in errors:
            self.team.post("gate", to, MessageType.FEEDBACK, None, error)

    # -- steps ---------------------------------------------------------------------------------
    def _designer(self) -> _Next | None:
        team = self.team
        if self._out_of_budget("designer"):
            return _Next.ESCALATED
        first = self.design is None
        title = "Draft design" if first else f"Revise design (round {team.rounds})"
        task = self._task(title, "designer")
        try:
            written = self.hooks.write_design(self.design, list(self.to_designer))
        except LLMOutputError as exc:
            team.charge(exc.input_tokens + exc.output_tokens)
            team.stall.spent("designer", exc.input_tokens + exc.output_tokens)
            self._done(task)
            message = unusable_answer(exc)
            self._gate_failed([message], "designer")
            if message not in self.to_designer:
                self.to_designer = [*self.to_designer, message]
            if self._gate_stalled("designer", 1):
                return _Next.ESCALATED
            return _Next.END_CYCLE
        except LLMConfigError:
            raise
        except LLMError as exc:
            self._done(task)
            return self._stop([request_failed("designer", exc)])
        team.charge(written.input_tokens + written.output_tokens)
        team.stall.spent("designer", written.input_tokens + written.output_tokens)
        self.design = self._tidy_design(written.value)
        team.write("designer", "design-draft", self.design)
        self._done(task)
        answers = self.hooks.answers(self.design)
        self.answered.update(a.ref for a in answers)
        for answer in answers:
            team.post("designer", "tester", MessageType.ANSWER, answer.ref, answer.text)
        errors = self.hooks.gate_design(self.design)
        if errors:
            self._gate_failed(errors, "designer")
            self.to_designer = errors
            if self._gate_stalled("designer", len(errors)):
                return _Next.ESCALATED
            return _Next.END_CYCLE
        team.stall.gate("designer", 0)
        self.to_designer = []
        if self.tests is not None:
            self.to_tester = [
                *self.to_tester,
                "the design was revised; re-check every case against it",
                *[f"answer to {a.ref}: {a.text}" for a in answers],
            ]
        self._checkpoint()  # spec 51 section 3: a tester that fails does not cost the design
        return None

    def _tester(self) -> _Next | None:
        team = self.team
        assert self.design is not None
        if self._out_of_budget("tester"):
            return _Next.ESCALATED
        title = "Write tests" if self.tests is None else f"Revise tests (round {team.rounds})"
        task = self._task(title, "tester")
        try:
            written = self.hooks.write_tests(self.design, self.tests, list(self.to_tester))
        except LLMOutputError as exc:
            team.charge(exc.input_tokens + exc.output_tokens)
            team.stall.spent("tester", exc.input_tokens + exc.output_tokens)
            self._done(task)
            message = unusable_answer(exc)
            self._gate_failed([message], "tester")
            if message not in self.to_tester:
                self.to_tester = [*self.to_tester, message]
            if self._gate_stalled("tester", 1):
                return _Next.ESCALATED
            return _Next.END_CYCLE
        except LLMConfigError:
            raise
        except LLMError as exc:
            self._done(task)
            return self._stop([request_failed("tester", exc)])
        team.charge(written.input_tokens + written.output_tokens)
        team.stall.spent("tester", written.input_tokens + written.output_tokens)
        self.tests = self._tidy(written.value)
        team.write("tester", "test-draft", self.tests)
        self._done(task)
        errors = self.hooks.gate_tests(self.design, self.tests)
        if errors:
            self._gate_failed(errors, "tester")
            self.to_tester = errors
            if self._gate_stalled("tester", len(errors)):
                return _Next.ESCALATED
            return _Next.END_CYCLE
        team.stall.gate("tester", 0)
        self.to_tester = []
        return None

    def _tidy_design(self, design: D) -> D:
        """Drop the sections and diagrams that fail their gate; the notes go to the advisories."""
        if self.hooks.tidy_design is None:
            return design
        tidied = self.hooks.tidy_design(design)
        for note in tidied.notes:
            self.team.post("gate", "designer", MessageType.FEEDBACK, None, note)
            if note not in self.team.advisory:
                self.team.advisory.append(note)
        return tidied.design

    def _tidy(self, tests: T) -> T:
        """Apply the clean-up hook; its notes go to the run record, its questions to the ledger."""
        if self.hooks.tidy_tests is None:
            return tests
        team = self.team
        tidied = self.hooks.tidy_tests(tests)
        for note in tidied.notes:
            team.post("gate", "tester", MessageType.FEEDBACK, None, note)
            if note not in team.advisory:
                team.advisory.append(note)
        # Only the latest draft counts: a later draft without the conflict withdraws its questions.
        team.offer_questions(TIDY_SOURCE, list(tidied.questions), replace=True)
        return tidied.tests

    def _cycle_until_ready(self) -> _Next:
        """Designer and tester work until both gates pass and no question is open."""
        exchanges = 0
        while True:
            if self.design is None or self.to_designer:
                outcome = self._designer()
                if outcome is not None:
                    return outcome
            if self.tests is None or self.to_tester:
                outcome = self._tester()
                if outcome is not None:
                    return outcome
            assert self.tests is not None
            asked = self.hooks.questions(self.tests)
            # A question about an item the designer already answered cannot be settled inside
            # the team (the information is missing): it stops blocking and is reported.
            questions = [q for q in asked if q.ref not in self.answered]
            stale = [q for q in asked if q.ref in self.answered]
            for question in stale:
                text = f"{question.ref}: {question.text}"
                if text not in self.unresolved:
                    self.team.post(
                        "tester", "customer", MessageType.QUESTION, question.ref, question.text
                    )
            self.unresolved = [f"{q.ref}: {q.text}" for q in stale]
            self.team.offer_questions(
                "tester", [QuestionDraft(refs=[q.ref], text=q.text) for q in stale], replace=True
            )
            if not questions:
                return _Next.READY
            for question in questions:
                self.team.post(
                    "tester", "designer", MessageType.QUESTION, question.ref, question.text
                )
            self.to_designer = [f"question {q.ref}: {q.text}" for q in questions]
            if exchanges >= MAX_EXCHANGES:
                return _Next.END_CYCLE
            exchanges += 1
            self.team.exchanges += 1

    def _review_one(
        self, owner: str, title: str, call: Callable[[], QaReview]
    ) -> list[QaIssue] | None:
        """One QA review; return its blocking issues, or None when the team escalated."""
        team = self.team
        if self._out_of_budget(f"qa-{owner}"):
            return None
        task = self._task(f"{title} (round {team.rounds})", "qa")
        try:
            outcome = call()
        except QaOutputInvalidError as exc:
            team.charge(exc.input_tokens + exc.output_tokens)
            self.to_designer = []
            self.to_tester = []
            self._stop([f"qa output invalid: {'; '.join(exc.errors)}"])
            return None
        except LLMConfigError:
            raise
        except LLMError as exc:
            self._done(task)
            self._stop([request_failed("qa", exc)])
            return None
        team.charge(outcome.input_tokens + outcome.output_tokens)
        team.stall.spent(f"qa-{owner}", outcome.input_tokens + outcome.output_tokens)
        outcome = team.limit_questions(outcome)
        team.write("qa", "qa-report", outcome.report)
        self._done(task)
        blocking: list[QaIssue] = []
        artifact = {"designer": "design", "tester": "tests"}.get(owner, owner)
        changed = team.changed_refs.get(artifact, set())
        issues, limited = team.settle(owner, outcome.report.issues, changed)
        if outcome.blocking_questions:
            self.input_questions[owner] = list(outcome.blocking_questions)
        for issue in issues:
            team.post("qa", owner, MessageType.FEEDBACK, issue.ref, format_issue(issue))
            if issue.severity == "advisory":
                team.advisory.append(format_issue(issue))
            else:
                blocking.append(issue)
        team.note_review(owner, [*outcome.notes, *limited], outcome.customer_questions)
        team.offer_questions("qa", outcome.question_drafts, replace=True)
        team.hold_objection(owner, blocking)
        return blocking

    def _wait_for_input(self) -> _Next:
        for owner, questions in self.input_questions.items():
            feedback = [f"customer answer required: {question.text}" for question in questions]
            if owner == "designer":
                self.to_designer = feedback
            else:
                self.to_tester = feedback
        self.team.waiting_for_input = True
        self.team.escalate(
            [
                "waiting for customer input: "
                + "; ".join(q.text for qs in self.input_questions.values() for q in qs)
            ]
        )
        self._checkpoint()
        return _Next.WAITING_FOR_INPUT

    def _review(self) -> _Next | None:
        """QA reviews design then tests; None means both passed."""
        team = self.team
        assert self.design is not None and self.tests is not None
        design, tests = self.design, self.tests
        self.input_questions = {}
        in_design = self._review_one(
            "designer", "Review design", lambda: self.hooks.review_design(design)
        )
        if in_design is None:
            return _Next.ESCALATED
        if self.input_questions and not in_design:
            return self._wait_for_input()
        if in_design and self.input_questions:
            # Spec 35 section 1.4: the designer fixes its own issues before the run waits; the
            # tests are written against a design that is about to change, so QA skips them.
            in_tests: list[QaIssue] = []
            tests_reviewed = False
        else:
            tests_reviewed = True
            reviewed = self._review_one(
                "tester", "Review tests", lambda: self.hooks.review_tests(design, tests)
            )
            if reviewed is None:
                return _Next.ESCALATED
            in_tests = reviewed
            if self.input_questions and not (in_design or in_tests):
                return self._wait_for_input()
        found = len(in_design) + len(in_tests)
        team.issues_raised += found
        self.open_blocking = found
        if not found:
            team.issues_resolved = team.issues_raised
            return None
        self.to_designer = [format_issue(i) for i in in_design]
        self.to_tester = [format_issue(i) for i in in_tests]
        self._checkpoint()
        current_blocking = {
            "design": {(issue.checklist_id, issue.ref) for issue in in_design},
            "tests": {(issue.checklist_id, issue.ref) for issue in in_tests},
        }
        if self.previous_blocking == current_blocking and any(current_blocking.values()):
            team.escalate(["no progress: the same QA blockers remained after a targeted revision"])
            return _Next.ESCALATED
        self.previous_blocking = current_blocking
        stalled = [
            reason
            for artifact, issues, reviewed in (
                ("design", in_design, True),
                ("tests", in_tests, tests_reviewed),
            )
            if reviewed and (reason := team.stall.reviewed(artifact, len(issues)))
        ]
        if stalled:
            team.escalate(stalled)
            return _Next.ESCALATED
        return _Next.END_CYCLE

    def run(self) -> DesignTestResult[D, T] | None:
        team = self.team
        while True:
            if team.rounds >= team.max_rounds:
                self._stop([f"max rounds reached ({team.max_rounds})"])
                return None
            if self._out_of_budget():
                return None
            team.begin_round()
            cycle = self._cycle_until_ready()
            if cycle is _Next.ESCALATED:
                return None
            if cycle is _Next.END_CYCLE:
                continue
            self._checkpoint()
            verdict = self._review()
            if verdict in {_Next.ESCALATED, _Next.WAITING_FOR_INPUT}:
                return None
            if verdict is None:
                assert self.design is not None and self.tests is not None
                return DesignTestResult(self.design, self.tests, tuple(self.unresolved))


def run_design_test_team(
    team: Team, hooks: DesignTestHooks[D, T], start: DesignTestStart[D, T] | None = None
) -> DesignTestResult[D, T] | None:
    """Return the accepted design and tests, or None after escalating."""
    return _Loop(team, hooks, start).run()
