"""Run workspace of a Phase Team: tasks, mailbox, budget and the run record.

Files live in ``projects/<project_id>/runs/RUN-####/`` (spec 04 section 2). Summary, tasks and
mailbox are committed once at the end; ``transcripts/`` stays local.
"""

import itertools
import json
import re
import time
from collections.abc import Callable, Collection, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from masterba.agents.delta import delta_view, item_lines
from masterba.agents.qa_reviewer import QaIssue, QaReview
from masterba.guard import Masker, masker_for
from masterba.llm import LLM, LLMError, LLMOutputError, LLMResult
from masterba.llm.base import T
from masterba.llm.naming import model_name
from masterba.models import QuestionDraft, TeamRun
from masterba.models.enums import QuestionOrigin, RunStage, TeamRunStatus
from masterba.team.models import (
    MessageType,
    RunCheckpoint,
    TaskStatus,
    TeamMessage,
    TeamTask,
)
from masterba.trace_store import NotFoundError, ProjectStore, get_config
from masterba.trace_store.git import commit_paths
from masterba.tracing import TRACE, RunTrace, now

# A job runner (the dashboard) sets this to receive one-line progress messages.
PROGRESS: ContextVar[Callable[[str], None] | None] = ContextVar("masterba_progress", default=None)
ARTIFACT_OWNERS = {
    "draft": "writer",
    "design-draft": "designer",
    "test-draft": "tester",
    "qa-report": "qa",
}
_RUN_DIR = re.compile(r"^RUN-(\d{4})$")
_OPEN = {TaskStatus.TODO, TaskStatus.IN_PROGRESS}
CHECKPOINT = "checkpoint.json"
LEFTOVER = "leftover.json"  # files of a killed system step, not tried yet (spec 47 section 6.20)
SPENT = "spent.txt"  # the tokens of the run so far, written at every call (spec 47 section 6.10)
OBJECTION_CAP = 10  # objections recorded as questions per escalated run (spec 13 section 3)
_RUN_GITIGNORE = (
    f"transcripts/\n{CHECKPOINT}\ncalls.jsonl\nstops.jsonl\nsandbox/\n{SPENT}\n{LEFTOVER}\n"
)
# The text `_objections` writes; `objection_key` reads it back (spec 13 section 6.1).
_OBJECTION = re.compile(r"^QA \(([^)]+)\), (RUN-\d{4}), (?:(\S+) of the draft|the draft): ")


def _spent(run_dir: Path) -> int:
    """The tokens a run counted at its last call; 0 when nothing readable is there."""
    try:
        return int((run_dir / SPENT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def _key_of(draft: QuestionDraft) -> tuple[str, str | None]:
    """(check id, ref) of a QA question built without keys: its text starts with `ID: `."""
    return draft.text.split(":", 1)[0], draft.refs[0] if draft.refs else None


def objection_key(text: str) -> tuple[str, str, str | None] | None:
    """(run id, checklist id, ref) of a QA objection question, None for any other text."""
    found = _OBJECTION.match(text)
    return (found[2], found[1], found[3]) if found else None


class SingleWriterError(Exception):
    """A role tried to write an artifact it does not own."""


class ResumeError(Exception):
    """A run cannot be resumed (spec 11 section 3.2)."""


def project_masker(store: ProjectStore) -> Masker:
    """The masker of a project's settings (spec 30); masking is on when there is no config."""
    try:
        return masker_for(get_config(store))
    except (NotFoundError, OSError, ValueError):
        return Masker()


def _dump(path: Path, data: Any) -> None:
    text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


GATE_STALL_DRAFTS = 3  # consecutive failing drafts of one role that end a run (spec 37)
QA_STALL_REVIEWS = 3  # reviews whose blocker counts never go down that end a run (spec 37)
LATE_BLOCKER_CAP = 5  # late blocking issues one review may keep (spec 39)


@dataclass
class Stall:
    """Spec 37: signs that a run is not getting closer, and the last cost of each role's call."""

    gate_errors: dict[str, list[int]] = field(default_factory=dict)
    blockers: dict[str, list[int]] = field(default_factory=dict)
    last_cost: dict[str, int] = field(default_factory=dict)
    # Spec 64: where a gate result and a review count are written in the run's trace.
    note: Callable[[str, dict[str, Any]], None] | None = field(default=None, repr=False)

    def gate(self, role: str, errors: int) -> str | None:
        """Record a draft's gate result (0 errors = passed); a reason when the gate stalls."""
        if self.note is not None:
            self.note("gate", {"role": role, "errors": errors})
        if errors == 0:
            self.gate_errors.pop(role, None)
            return None
        counts = [*self.gate_errors.get(role, []), errors][-GATE_STALL_DRAFTS:]
        self.gate_errors[role] = counts
        if len(counts) == GATE_STALL_DRAFTS and counts[-1] >= counts[0]:
            return (
                f"no progress: the {role} gate failed {GATE_STALL_DRAFTS} times "
                "without fewer errors"
            )
        return None

    def reviewed(self, artifact: str, blocking: int) -> str | None:
        """Record one artifact's blocker count; a reason when it did not go down twice in a row.

        `Team.settle` keeps later blockers within the first review's set, so the count can only
        stay level by swapping blockers: the identical-set rule of spec 16 does not see that.
        """
        if self.note is not None:
            self.note("review", {"artifact": artifact, "blocking": blocking})
        counts = [*self.blockers.get(artifact, []), blocking][-QA_STALL_REVIEWS:]
        self.blockers[artifact] = counts
        rising = all(x <= y for x, y in itertools.pairwise(counts))
        if blocking and len(counts) == QA_STALL_REVIEWS and rising:
            return (
                f"no progress: QA blockers of the {artifact} did not go down in "
                f"{QA_STALL_REVIEWS - 1} reviews"
            )
        return None

    def spent(self, role: str, tokens: int) -> None:
        self.last_cost[role] = tokens

    def would_exceed(self, role: str, used: int, budget: int | None) -> str | None:
        """A reason when the role's next call, priced as its last one, would pass the budget."""
        estimate = self.last_cost.get(role)
        if budget is None or estimate is None or used + estimate <= budget:
            return None
        return f"token budget would be exceeded ({used} + ~{estimate} > {budget})"


@dataclass
class Team:
    store: ProjectStore
    run_id: str
    stage: RunStage
    max_rounds: int
    token_budget: int | None
    rounds: int = 0
    tokens_used: int = 0
    issues_raised: int = 0
    issues_resolved: int = 0
    escalations: list[str] = field(default_factory=list)
    advisory: list[str] = field(default_factory=list)
    customer_questions: list[str] = field(default_factory=list)
    tasks: list[TeamTask] = field(default_factory=list)
    messages: list[TeamMessage] = field(default_factory=list)
    log_count: int = 0
    exchanges: int = 0
    trigger: str = "initial"
    upstream: dict[str, int] = field(default_factory=dict)
    resumed: int = 0
    carried_tasks: int = 0
    waiting_for_input: bool = False
    budget_warning_emitted: bool = False
    blocking_seen: dict[str, set[tuple[str, str | None]]] = field(default_factory=dict)
    question_sources: dict[str, list[QuestionDraft]] = field(default_factory=dict)
    # Spec 35: the QA question budget of the run, the keys asked in it and those deferred.
    question_budget: int = 8
    qa_asked: set[tuple[str, str | None]] = field(default_factory=set)
    qa_questions: dict[tuple[str, str | None], QuestionDraft] = field(default_factory=dict)
    deferred: set[tuple[str, str | None]] = field(default_factory=set)
    # Spec 35: "delta" shows QA only what changed since the artifact's previous review.
    qa_scope: str = "full"
    # Spec 38: "patch" asks designers and testers for patches from the second draft on.
    revision_mode: str = "full"
    reviewed_lines: dict[str, dict[str, str]] = field(default_factory=dict)
    # Spec 39: refs whose view block changed since the artifact's previous review.
    changed_refs: dict[str, set[str]] = field(default_factory=dict)
    # Spec 39: checks whose late blocking issues stay blocking.
    keeps_blocking: set[str] = field(default_factory=set)
    facts: Callable[[], str] = lambda: ""  # the confirmed block for model calls (spec 13 section 5)
    objections: dict[str, list[QaIssue]] = field(default_factory=dict)
    # (checklist id, ref) -> the question whose answer accepted the draft as it is
    waived: dict[tuple[str, str | None], str] = field(default_factory=dict)
    # Chunk_Refs shown to each writer role in this run; shared with the KnowledgeSession
    kb_seen_refs: dict[str, set[str]] = field(default_factory=dict)
    # Spec 30: one value-to-token table per run, for model requests and transcripts.
    masker: Masker = field(default_factory=Masker)
    stall: Stall = field(default_factory=Stall)

    def __post_init__(self) -> None:
        self.stall.note = self.trace.add

    @property
    def trace(self) -> RunTrace:
        """The run's `trace.jsonl` (spec 64)."""
        return RunTrace(self.run_dir)

    def _opened(self) -> None:
        self.trace.add(
            "open",
            {
                "run": self.run_id,
                "project": self.store.project_id,
                "stage": self.stage.value,
                "trigger": self.trigger,
                "resumed": self.resumed,
            },
        )

    @classmethod
    def open(
        cls,
        store: ProjectStore,
        stage: RunStage,
        max_rounds: int,
        token_budget: int | None,
        trigger: str = "initial",
    ) -> "Team":
        runs = store.path / "runs"
        used = [int(m[1]) for p in runs.glob("RUN-*") if (m := _RUN_DIR.match(p.name))]
        run_id = f"RUN-{max(used, default=0) + 1:04d}"
        team = cls(store, run_id, stage, max_rounds, token_budget, trigger=trigger)
        team.masker = project_masker(store)
        team.transcripts_dir.mkdir(parents=True)
        (team.run_dir / ".gitignore").write_text(_RUN_GITIGNORE, encoding="utf-8")
        team._opened()
        return team

    @classmethod
    def reopen(
        cls,
        store: ProjectStore,
        stage: RunStage,
        run_id: str,
        more_rounds: int,
        token_budget: int | None,
        allow_done: bool = False,
    ) -> tuple["Team", RunCheckpoint]:
        """Reopen an escalated run from its checkpoint (spec 11 section 3.2).

        `allow_done` also accepts a run that ended `done` (spec 44 10.32, 10.35).
        """
        run_dir = store.path / "runs" / run_id
        if not _RUN_DIR.match(run_id) or not (run_dir / "team-summary.json").is_file():
            raise ResumeError(f"run {run_id} does not exist")
        summary = TeamRun.model_validate(_load(run_dir / "team-summary.json"))
        if summary.stage is not stage:
            raise ResumeError(f"run {run_id} belongs to the {summary.stage.value} stage")
        reopenable = {TeamRunStatus.ESCALATED, TeamRunStatus.WAITING_FOR_INPUT}
        if allow_done:
            reopenable = {TeamRunStatus.DONE, *reopenable}
        if summary.status not in reopenable:
            raise ResumeError(
                f"run {run_id} ended {summary.status.value}; only stopped runs resume"
            )
        if not (run_dir / CHECKPOINT).is_file():
            # No draft ever passed the gate, so there is nothing to continue from.
            raise ResumeError(
                f"run {run_id} has no checkpoint: no draft of it passed the gate; "
                "start a new run without --resume"
            )
        checkpoint = RunCheckpoint.model_validate(_load(run_dir / CHECKPOINT))
        tasks = [TeamTask.model_validate(t) for t in _load(run_dir / "team-tasks.json")]
        messages = [TeamMessage.model_validate(m) for m in _load(run_dir / "mailbox.json")]
        used = max(checkpoint.tokens_used, summary.tokens_used or 0, _spent(run_dir))
        team = cls(
            store,
            run_id,
            stage,
            summary.rounds + more_rounds,
            token_budget,
            rounds=summary.rounds,
            # tokens spent after the last checkpoint (a stopped slice, a killed run) still count
            tokens_used=used,
            issues_raised=checkpoint.issues_raised,
            issues_resolved=checkpoint.issues_resolved,
            customer_questions=list(checkpoint.customer_questions),
            tasks=tasks,
            messages=messages,
            trigger=summary.trigger,
            upstream=dict(checkpoint.upstream),
            resumed=summary.resumed + 1,
            carried_tasks=len(tasks),
            budget_warning_emitted=token_budget is not None and used >= token_budget * 0.8,
            blocking_seen={a: set(pairs) for a, pairs in checkpoint.blocking_seen.items()},
            kb_seen_refs={r: set(refs) for r, refs in checkpoint.kb_seen_refs.items()},
            qa_asked={(c, r) for c, r in checkpoint.qa_asked},
            deferred={(c, r) for c, r in checkpoint.qa_deferred},
            reviewed_lines={a: dict(lines) for a, lines in checkpoint.reviewed_lines.items()},
        )
        team.masker = project_masker(store)
        team.transcripts_dir.mkdir(parents=True, exist_ok=True)
        team.log_count = len(list(team.transcripts_dir.iterdir()))
        (run_dir / ".gitignore").write_text(_RUN_GITIGNORE, encoding="utf-8")
        team._opened()
        return team, checkpoint

    @property
    def run_dir(self) -> Path:
        return self.store.path / "runs" / self.run_id

    @property
    def transcripts_dir(self) -> Path:
        return self.run_dir / "transcripts"

    def emit(self, message: str) -> None:
        listener = PROGRESS.get()
        if listener is not None:
            listener(message)

    def begin_round(self) -> int:
        self.rounds += 1
        self.trace.add("round", {"round": self.rounds})
        self.emit(f"{self.run_id} {self.stage.value}: round {self.rounds} started")
        return self.rounds

    def add_task(self, title: str, owner: str, depends_on: tuple[str, ...] = ()) -> str:
        task = TeamTask(
            id=f"T-{len(self.tasks) + 1:02d}",
            title=title,
            owner=owner,
            status=TaskStatus.TODO,
            depends_on=list(depends_on),
        )
        self.tasks = [*self.tasks, task]
        return task.id

    def set_status(self, task_id: str, status: TaskStatus) -> None:
        self.tasks = [
            t.model_copy(update={"status": status}) if t.id == task_id else t for t in self.tasks
        ]

    def post(
        self, sender: str, to: str, kind: MessageType, ref: str | None, body: str
    ) -> TeamMessage:
        message = TeamMessage(
            sender=sender, to=to, type=kind, ref=ref, round=max(self.rounds, 1), body=body
        )
        self.messages = [*self.messages, message]
        return message

    def write(self, role: str, artifact: str, value: BaseModel) -> None:
        """Record an artifact; only its owner may (single-writer rule)."""
        owner = ARTIFACT_OWNERS.get(artifact)
        if owner is None or owner != role:
            raise SingleWriterError(f"{role!r} may not write {artifact!r} (owner: {owner!r})")
        self.log(artifact, value.model_dump_json(indent=2))

    def log(self, name: str, text: str) -> None:
        self.log_count += 1
        path = self.transcripts_dir / f"{self.log_count:03d}-round-{self.rounds}-{name}.txt"
        # Spec 30: no secret or personal value is ever written to a transcript.
        path.write_text(self.masker.redact(text) + "\n", encoding="utf-8")

    def charge(self, tokens: int) -> None:
        self.tokens_used += tokens
        if self.run_dir.is_dir():
            (self.run_dir / SPENT).write_text(f"{self.tokens_used}\n", encoding="utf-8")
        if (
            not self.budget_warning_emitted
            and self.token_budget is not None
            and self.tokens_used >= self.token_budget * 0.8
        ):
            self.budget_warning_emitted = True
            self.emit(f"token budget warning: {self.tokens_used}/{self.token_budget} tokens used")

    def set_budget(self, budget: int | None) -> bool:
        """Take a budget raised or lowered while the run runs (spec 55 section 4)."""
        if budget == self.token_budget:
            return False
        before, self.token_budget = self.token_budget, budget
        self.budget_warning_emitted = budget is not None and self.tokens_used >= budget * 0.8
        shown = ["none" if b is None else str(b) for b in (before, budget)]
        self.emit(f"{self.run_id} token budget read again: {shown[0]} -> {shown[1]}")
        return True

    def budget_exhausted(self) -> bool:
        return self.token_budget is not None and self.tokens_used >= self.token_budget

    def escalate(self, reasons: list[str]) -> None:
        self.escalations = [*self.escalations, *reasons]

    def save_checkpoint(
        self, drafts: dict[str, BaseModel | None], feedback: dict[str, Sequence[str]]
    ) -> None:
        """Keep the last validated drafts on disk (gitignored), so the run can resume."""
        checkpoint = RunCheckpoint(
            stage=self.stage,
            round=max(self.rounds, 1),
            upstream=self.upstream,
            drafts={k: v.model_dump(mode="json") if v else None for k, v in drafts.items()},
            feedback={k: list(v) for k, v in feedback.items()},
            customer_questions=list(self.customer_questions),
            tokens_used=self.tokens_used,
            issues_raised=self.issues_raised,
            issues_resolved=self.issues_resolved,
            blocking_seen={
                artifact: sorted(pairs, key=lambda p: (p[0], p[1] or ""))
                for artifact, pairs in self.blocking_seen.items()
            },
            kb_seen_refs={role: sorted(refs) for role, refs in self.kb_seen_refs.items()},
            qa_asked=sorted(self.qa_asked, key=lambda k: (k[0], k[1] or "")),
            qa_deferred=sorted(self.deferred, key=lambda k: (k[0], k[1] or "")),
            reviewed_lines={a: dict(lines) for a, lines in self.reviewed_lines.items()},
        )
        _dump(self.run_dir / CHECKPOINT, checkpoint.model_dump(mode="json"))

    def settle(
        self, artifact: str, issues: Sequence[QaIssue], changed: Collection[str] = ()
    ) -> tuple[list[QaIssue], list[str]]:
        """Only the first review of an artifact may raise any blocking issue (spec 11 1.5).

        Later reviews keep an issue blocking when the same (checklist id, ref) was blocking
        before. A new blocking issue stays blocking when its item is in `changed` or its check
        keeps blocking (spec 39), up to `LATE_BLOCKER_CAP` per review; every other one becomes
        advisory, with a note for the mailbox. An objection the customer waived never blocks
        again in this run (spec 13 section 6.1).
        """
        first = artifact not in self.blocking_seen
        seen = self.blocking_seen.setdefault(artifact, set())
        settled: list[QaIssue] = []
        notes: list[str] = []
        late = 0
        for issue in issues:
            key = (issue.checklist_id, issue.ref)
            where = issue.ref or "document"
            if issue.severity == "blocking" and key in self.waived:
                settled.append(issue.model_copy(update={"severity": "advisory"}))
                notes.append(
                    f"[{issue.checklist_id}] {where}: waived by the customer ({self.waived[key]})"
                )
                continue
            if issue.severity == "blocking" and not first and key not in seen:
                matters = (issue.ref is not None and issue.ref in changed) or (
                    issue.checklist_id in self.keeps_blocking
                )
                if not matters or late >= LATE_BLOCKER_CAP:
                    settled.append(issue.model_copy(update={"severity": "advisory"}))
                    notes.append(
                        f"[{issue.checklist_id}] {where}: downgraded (new after the first review)"
                    )
                    continue
                late += 1
            if issue.severity == "blocking":
                seen.add(key)
            settled.append(issue)
        return settled, notes

    def offer_questions(
        self, source: str, drafts: Sequence[QuestionDraft], replace: bool = False
    ) -> None:
        """Questions for the customer, by the role that raised them (spec 13 section 3)."""
        kept = [] if replace else self.question_sources.get(source, [])
        self.question_sources[source] = [*kept, *drafts]

    def limit_questions(self, outcome: QaReview) -> QaReview:
        """Spec 35 section 1: one record per (check, ref), and a budget for what stops the run.

        A blocking customer question beyond the budget is deferred: it stays a question in the
        ledger (the customer decides it, spec 35 section 7) but no longer blocks the run.
        """
        notes = list(outcome.notes)
        blocking_keys = outcome.blocking_keys or tuple(
            _key_of(q) for q in outcome.blocking_questions
        )
        question_keys = outcome.question_keys or tuple(_key_of(q) for q in outcome.question_drafts)
        kept: list[QuestionDraft] = []
        kept_keys: list[tuple[str, str | None]] = []
        over: set[tuple[str, str | None]] = set()
        for draft, key in zip(outcome.blocking_questions, blocking_keys, strict=True):
            if key in self.qa_asked or len(self.qa_asked) < self.question_budget:
                self.qa_asked.add(key)
                kept.append(draft)
                kept_keys.append(key)
            else:
                over.add(key)
                self.deferred.add(key)
                notes.append(
                    f"[{key[0]}] {key[1] or 'document'}: question deferred "
                    f"(budget of {self.question_budget} used); it stays in the ledger"
                )
        for draft, key in zip(outcome.question_drafts, question_keys, strict=True):
            if key in over and draft.origin is QuestionOrigin.QA_BLOCKER:
                draft = draft.model_copy(update={"origin": QuestionOrigin.AGENT})
            self.qa_questions[key] = draft
        return replace(
            outcome,
            notes=tuple(notes),
            blocking_questions=tuple(kept),
            blocking_keys=tuple(kept_keys),
            question_drafts=tuple(self.qa_questions.values()),
            question_keys=tuple(self.qa_questions),
        )

    def review_view(self, artifact: str, view: str, owner: str | None = None) -> str:
        """The view QA gets: all of it at first, then what changed (spec 35 section 3).

        `owner` is the role whose open blocking issues keep their items in full.
        """
        open_refs = {i.ref for i in self.objections.get(owner or "", []) if i.ref}
        previous = self.reviewed_lines.get(artifact)
        shown = delta_view(view, previous, open_refs)
        current = item_lines(view)
        self.changed_refs[artifact] = {
            ref for ref, block in current.items() if previous is None or previous.get(ref) != block
        }
        self.reviewed_lines[artifact] = current
        if shown.note:
            self.emit(f"{self.run_id} QA {artifact}: {shown.note}")
        return shown.text if self.qa_scope == "delta" else view

    def hold_objection(self, owner: str, issues: Sequence[QaIssue]) -> None:
        """The blocking issues of the owner's latest review; they matter if the run escalates."""
        self.objections[owner] = list(issues)

    def _objections(self) -> list[QuestionDraft]:
        found = [
            QuestionDraft(
                origin=QuestionOrigin.QA_BLOCKER,
                refs=[],
                text=(
                    f"QA ({issue.checklist_id}), {self.run_id}, "
                    f"{f'{issue.ref} of the draft' if issue.ref else 'the draft'}: "
                    f"{issue.message} Specify the missing detail or accept the draft as it is."
                ),
            )
            for issues in self.objections.values()
            for issue in issues
        ]
        return found

    def collected_questions(self, escalated: bool = False) -> list[QuestionDraft]:
        questions = [q for drafts in self.question_sources.values() for q in drafts]
        if escalated:
            questions.extend(self._objections()[:OBJECTION_CAP])
        return questions

    def note_review(self, to: str, notes: Sequence[str], questions: Sequence[str]) -> None:
        """Record what QA normalisation changed (spec 11 section 1)."""
        for note in notes:
            self.post("qa", to, MessageType.FEEDBACK, None, note)
        for question in questions:
            if question not in self.customer_questions:
                self.customer_questions.append(question)

    def finish(self, status: TeamRunStatus) -> TeamRun:
        """Write summary, tasks and mailbox and commit them as one commit."""
        if self.waiting_for_input:
            status = TeamRunStatus.WAITING_FOR_INPUT
        if status in {TeamRunStatus.ESCALATED, TeamRunStatus.WAITING_FOR_INPUT}:
            self.tasks = [
                t.model_copy(update={"status": TaskStatus.BLOCKED}) if t.status in _OPEN else t
                for t in self.tasks
            ]
        elif status is TeamRunStatus.DONE and any(
            t.status is not TaskStatus.DONE for t in self.tasks[self.carried_tasks :]
        ):
            raise RuntimeError("a team cannot finish done with unfinished tasks")
        if status is TeamRunStatus.ESCALATED:
            left_out = len(self._objections()) - OBJECTION_CAP
            if left_out > 0:
                self.escalations.append(
                    f"{left_out} more QA objections were not recorded as questions"
                )
        summary = TeamRun(
            run_id=self.run_id,
            stage=self.stage,
            trigger=self.trigger,
            status=status,
            rounds=self.rounds,
            issues_raised=self.issues_raised,
            issues_resolved=self.issues_resolved,
            escalations=list(self.escalations),
            tokens_used=self.tokens_used,
            token_budget=self.token_budget,
            customer_questions=list(self.customer_questions),
            resumed=self.resumed,
        )
        files = {
            "team-summary.json": summary.model_dump(mode="json"),
            "team-tasks.json": [t.model_dump(mode="json") for t in self.tasks],
            "mailbox.json": [m.model_dump(mode="json") for m in self.messages],
        }
        self.trace.add(
            "finish", {"status": status.value, "rounds": self.rounds, "tokens": self.tokens_used}
        )
        paths = [self.run_dir / ".gitignore"]
        for name, data in files.items():
            _dump(self.run_dir / name, data)
            paths.append(self.run_dir / name)
        if (self.run_dir / TRACE).is_file():
            paths.append(self.run_dir / TRACE)  # spec 64: committed with the run record
        suffix = " (resumed)" if self.resumed else ""
        commit_paths(
            self.store.root,
            paths,
            f"run({self.store.project_id}): {self.run_id} {status.value}{suffix}",
        )
        self.emit(f"{self.run_id} {self.stage.value}: {status.value} after {self.rounds} round(s)")
        return summary


@dataclass
class RecordingLLM:
    """Wraps a model so every request and response lands in the run's transcripts."""

    inner: LLM
    team: Team
    # Spec 17 section 6: an answer that could not be read is marked, so a replay gives it back
    # as unreadable. The implementation loop marks it itself (with the role) and turns this off.
    mark_unusable: bool = True
    # Spec 64: the role the trace names; the tool name when none is given.
    role: str = ""

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        # Spec 64: a model measured by a `RunLedger` is traced there, not twice.
        if getattr(self.inner, "traced", False):
            return self._generate(system=system, user=user, output=output, tool_name=tool_name)
        at, start = now(), time.monotonic()
        chars = len(system) + len(user)

        def trace(tokens: tuple[int, int], result: str, cached: int = 0) -> None:
            self.team.trace.call(
                role=self.role or tool_name,
                model=model_name(self.inner),
                at=at,
                seconds=time.monotonic() - start,
                tokens=tokens,
                cached=cached,
                chars=chars,
                result=result,
                tool=tool_name,
                round=self.team.rounds,
            )

        try:
            result = self._generate(system=system, user=user, output=output, tool_name=tool_name)
        except LLMOutputError as error:
            trace((error.input_tokens, error.output_tokens), "unreadable")
            raise
        except LLMError:
            trace((0, 0), "no answer")
            raise
        trace((result.input_tokens, result.output_tokens), "accepted", result.cached_tokens)
        return result

    def _generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        facts = self.team.facts()
        if facts:
            user = f"{user}\n\n{facts}"
        # Spec 30 section 2.2: the model sees tokens, the gates see the restored answer.
        masker = self.team.masker
        user = masker.mask(user)
        self.team.log(f"{tool_name}-request", f"{system}\n\n--- user ---\n\n{user}")
        try:
            result = self.inner.generate(
                system=system, user=user, output=output, tool_name=tool_name
            )
        except LLMOutputError as error:
            if self.mark_unusable:
                self.team.log(f"{tool_name}-unusable", str(error))
            raise
        self.team.log(f"{tool_name}-response", result.value.model_dump_json(indent=2))
        value = masker.unmask_model(result.value)
        return LLMResult(
            value, result.input_tokens, result.output_tokens, result.cached_tokens, result.estimated
        )
