"""What a run of the implementation team carries from slice to slice (spec 47 section 8)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from masterba.agents.qa_reviewer import Checklist
from masterba.impl.agents import Dispute
from masterba.impl.architecture import Architecture
from masterba.impl.budget import TokenLimits
from masterba.impl.carry import DEFAULT_LINES, CarryNote
from masterba.impl.design_scope import DesignScope
from masterba.impl.ledger import RunLedger
from masterba.impl.readiness import Readiness
from masterba.impl.review import (
    load_checklists,
)
from masterba.impl.sandbox import Limits, Sandbox
from masterba.impl.stack import StackProfile
from masterba.impl.tiers import ModelPicker
from masterba.models import Slice, TestCaseItem
from masterba.models.enums import DocLanguage
from masterba.team.workspace import Team

DEFAULT_MAX_ATTEMPTS = 4
MAX_ADVISORIES = 20  # advisories kept per slice in the checkpoint


@dataclass
class SliceStats:
    red_attempts: int = 0
    green_attempts: int = 0
    upgraded: list[str] = field(default_factory=list)
    review_rounds: int = 0
    questions: int = 0
    gate_failures: int = 0
    advisories: list[str] = field(default_factory=list)
    # Spec 67 section 4: the fix notes shown to the slice, and those it was stopped for again.
    carried: list[str] = field(default_factory=list)
    repeated: list[str] = field(default_factory=list)
    # Spec 68 section 2: the keys of the fix notes the slice made, for the ledger.
    fixed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "red_attempts": self.red_attempts,
            "green_attempts": self.green_attempts,
            "upgraded": list(self.upgraded),
            "review_rounds": self.review_rounds,
            "questions": self.questions,
            "gate_failures": self.gate_failures,
            "advisories": list(self.advisories),
            "carried": list(self.carried),
            "repeated": list(self.repeated),
            "fixed": list(self.fixed),
        }

    def advise(self, lines: Sequence[str]) -> None:
        for line in lines:
            if line not in self.advisories and len(self.advisories) < MAX_ADVISORIES:
                self.advisories.append(line)


@dataclass(frozen=True)
class ChangeBrief:
    """A run that applies a Decision Record (spec 44 section 10.1): what changed since the code."""

    changed_tests: frozenset[str]
    notes: dict[str, list[str]]
    # The slices that ran before and run again; the others in the plan are new work (10.3).
    redo: frozenset[str] = frozenset()
    dr_id: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "dr_id": self.dr_id,
            "redo": sorted(self.redo),
            "changed_tests": sorted(self.changed_tests),
            "notes": self.notes,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ChangeBrief":
        return cls(
            frozenset(data.get("changed_tests", [])),
            {k: list(v) for k, v in (data.get("notes") or {}).items()},
            frozenset(data.get("redo", [])),
            str(data.get("dr_id", "")),
        )


@dataclass
class ImplContext:
    team: Team
    picker: ModelPicker
    sandbox: Sandbox
    profile: StackProfile
    workspace: Path
    architecture: Architecture
    cases: dict[str, TestCaseItem]
    design_lines: dict[str, str]
    conventions: str
    # Called after a slice is green, to commit it (spec 44 section 2.4).
    checkpoint: Callable[[Slice, dict[str, SliceStats]], None]
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    limits: Limits = field(default_factory=Limits)
    stats: dict[str, SliceStats] = field(default_factory=dict)
    tokens_by_model: dict[str, int] = field(default_factory=dict)
    language: DocLanguage = DocLanguage.JA
    checklists: Sequence[Checklist] = field(default_factory=load_checklists)
    # The tokens each role spent on its last call: the estimate of its next one (spec 37 s. 3).
    last_cost: dict[str, int] = field(default_factory=dict)
    # Why the last unusable answer of each role could not be used (spec 51 section 4).
    unread: dict[str, str] = field(default_factory=dict)
    # False when the stack option `frontend` is `none`: no screens in the briefs, no ST step.
    frontend: bool = True
    # The latest result of every test case and the latest coverage per file (the report).
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    coverage: dict[str, float] = field(default_factory=dict)
    tokens_by_role: dict[str, int] = field(default_factory=dict)
    # Set when the run applies a DR: only changed test cases are red, the brief shows the change.
    change: ChangeBrief | None = None
    # Approved decisions, one line each (spec 44 10.16): they win over the Basic Design.
    decisions: tuple[str, ...] = ()
    # The items each decision names, by the id of the decision (spec 47 section 6.4).
    decision_items: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Trace links of the design items: item to what it realizes or refines (spec 44 10.18).
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The routes and role codes the documents name (spec 45 section 5): the scope gate.
    scope: DesignScope = field(default_factory=DesignScope)
    # The slices the run split after a stall (spec 45 section 4.1): at most one re-plan a run.
    replanned: tuple[str, ...] = ()
    # Spec 47 section 4: the readiness review; `cases` holds no manual case.
    readiness: Readiness | None = None
    # Spec 47 section 5.3: True once the smoke case of the first path passed.
    smoke: bool = False
    # Spec 47 section 5.6: the ST cases that wait, with the slice each waits for; and, during the
    # early step of a slice, the slices a case may wait for.
    waiting: dict[str, str] = field(default_factory=dict)
    unbuilt: tuple[Slice, ...] = ()
    # Spec 47 section 5.6: findings of a review by the later slice that has to settle them.
    handed: dict[str, list[str]] = field(default_factory=dict)
    # Spec 67: what the finished slices of the run had to fix, and the most lines a brief shows
    # of it (`ProjectConfig.impl_carry_notes`; 0 shows none).
    carried: list[CarryNote] = field(default_factory=list)
    carry_limit: int = DEFAULT_LINES
    # Spec 72: the coder may answer with edits (`ProjectConfig.impl_code_edits`); the problems
    # of the edits of its last answer; a role moves to the strong tier only when its failure
    # changed (`ProjectConfig.impl_upgrade_on_change`). Off unless the run's config says.
    code_edits: bool = False
    edit_problems: list[str] = field(default_factory=list)
    upgrade_on_change: bool = False
    # Spec 47 section 5.2: the slice a stop left green, before its early cases and review were
    # through: `slice`, its `test_files` and the text `before` it of each file it changed.
    green: dict[str, Any] = field(default_factory=dict)
    # Spec 47 section 6.12: the findings the coder showed to be wrong since the last review.
    disputes: list[Dispute] = field(default_factory=list)
    # Spec 47 section 6.11: the workspace the review of the system step compares with; None is
    # the start of the step.
    review_base: dict[str, str] | None = None
    # Spec 47 section 6.10: the files a killed system step left, by path; None is a deleted one.
    leftover: dict[str, str | None] = field(default_factory=dict)
    # Spec 47 section 6.4: the files a role asked for in a slice, by (slice, role).
    asked_files: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    # Spec 47 section 6.4: the ledger marks a request longer than this (characters).
    brief_limit: int | None = None
    # Spec 47 section 3: one line per model call; the run's folder unless one is given.
    calls: RunLedger | None = None
    # Spec 55: the tokens of each part of the run (a slice, a redo, the system step), read
    # from the ledger at the first check; and the limits as they were read last.
    parts: dict[str, int] | None = None
    token_limits: TokenLimits | None = None

    @property
    def ledger(self) -> RunLedger:
        if self.calls is None:
            self.calls = RunLedger(self.team.run_dir, limit=self.brief_limit)
        return self.calls
