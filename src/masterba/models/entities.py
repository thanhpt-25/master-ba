"""Core entities (specs/01-data-contracts.md section 2)."""

import datetime as dt
from typing import Annotated, Any, Literal, Self

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from masterba.models.base import FrozenModel
from masterba.models.enums import (
    DocLanguage,
    DocStatus,
    DocType,
    DrStatus,
    DrTrigger,
    ItemStatus,
    LinkType,
    PropagationMode,
    QuestionOrigin,
    QuestionStatus,
    ReqCategory,
    RunStage,
    TeamRunStatus,
    TemplateSource,
)
from masterba.models.ids import (
    COMPANY_ID_PATTERN,
    DocId,
    DrId,
    NodeId,
    ProjectId,
    QuestionId,
    ReqId,
    ReqOrItemRef,
    RunId,
    TeamTrigger,
    doc_type_of,
)
from masterba.models.sandbox_clock import check_policy, check_time_zone


class RequirementItem(FrozenModel):
    id: ReqId
    source_ref: str = Field(min_length=1)
    text: str = Field(min_length=1)
    category: ReqCategory
    parent_id: ReqId | None = None
    status: ItemStatus = ItemStatus.ACTIVE

    @model_validator(mode="after")
    def _no_self_parent(self) -> Self:
        if self.parent_id == self.id:
            raise ValueError("parent_id must differ from id")
        return self


class Document(FrozenModel):
    id: DocId
    type: DocType
    version: int = Field(ge=1)
    status: DocStatus
    template_id: str = Field(min_length=1)
    content_ref: str
    render_ref: str | None = None
    project_id: ProjectId

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if doc_type_of(self.id) != self.type.value:
            raise ValueError(f"type {self.type.value} does not match id {self.id}")
        if not self.content_ref.endswith(f"{self.id}.v{self.version}.json"):
            raise ValueError("content_ref must end with <DOC_ID>.v<version>.json")
        return self


class TraceLink(FrozenModel):
    """Directed from the upstream artifact to the downstream one."""

    from_id: NodeId
    to_id: NodeId
    link_type: LinkType

    @model_validator(mode="after")
    def _distinct_ends(self) -> Self:
        if self.from_id == self.to_id:
            raise ValueError("from_id and to_id must differ")
        return self


class DecisionRecord(FrozenModel):
    id: DrId
    date: dt.date
    trigger: DrTrigger
    description: str = Field(min_length=1)
    decision: str | None = None
    rationale: str | None = None
    impacted_items: list[ReqOrItemRef]
    affected_documents: list[DocId]
    status: DrStatus
    approver: str | None = None
    # Spec 45: where an autonomous DR came from (the run and the escalation that exposed the gap).
    source: str | None = None

    @model_validator(mode="after")
    def _approval_fields(self) -> Self:
        if self.status is not DrStatus.PROPOSED and not (self.approver and self.decision):
            raise ValueError("approver and decision are required once a DR leaves 'proposed'")
        return self


class QuestionDraft(FrozenModel):
    """A question an agent raised, before it is recorded in the ledger (spec 13 section 3)."""

    origin: QuestionOrigin = QuestionOrigin.AGENT
    refs: list[str] = Field(default_factory=list)
    text: str = Field(min_length=1)


class Question(FrozenModel):
    """A point only the customer can settle (specs/13-customer-questions.md section 2)."""

    id: QuestionId
    origin: QuestionOrigin
    stage: DocType
    run_id: RunId
    refs: list[str] = Field(default_factory=list)
    text: str = Field(min_length=1)
    status: QuestionStatus
    asked_on: dt.date
    answer: str | None = None
    answered_by: str | None = None
    answered_on: dt.date | None = None
    dr_id: DrId | None = None
    source: str | None = None
    # The customer accepts the draft: QA may not block on this objection again (spec 13 6.1).
    waived: bool = False

    @model_validator(mode="after")
    def _answer_fields(self) -> Self:
        given = [self.answer, self.answered_by, self.answered_on, self.dr_id]
        answered = self.status is QuestionStatus.ANSWERED
        if answered and not all(given):
            raise ValueError("an answered question needs answer, answered_by, answered_on, dr_id")
        if not answered and any(given):
            raise ValueError("only an answered question has answer fields")
        if self.source and not answered:
            raise ValueError("only an answered question has a source")
        if self.waived and not (answered and self.origin is QuestionOrigin.QA_BLOCKER):
            raise ValueError("only an answered QA blocker can waive its objection")
        return self


TEMPLATE_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,40}$"
TemplateValueType = Literal["text", "choice", "date", "number"]


class TemplateField(FrozenModel):
    """A value the customer's template asks for that MasterBA did not write (spec 59)."""

    key: str = Field(pattern=TEMPLATE_KEY_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    value_type: TemplateValueType = "text"
    choices: list[str] = Field(default_factory=list)
    required: bool = True
    hint: str = ""  # what the value is, for the agent that fills it

    @model_validator(mode="after")
    def _choices(self) -> Self:
        if (self.value_type == "choice") != bool(self.choices):
            raise ValueError("a choice field needs choices; other fields take none")
        if len(self.choices) != len(set(self.choices)):
            raise ValueError("choices repeat")
        return self


class TemplateDefinition(FrozenModel):
    company_id: str = Field(min_length=1)
    doc_type: DocType
    source: TemplateSource
    sheet_map: dict[str, Any]
    cell_bindings: dict[str, Any]
    validation_rules: list[dict[str, Any]]
    # Spec 59: values the set's templates ask for beyond the item fields; left out when empty.
    template_fields: list[TemplateField] = Field(default_factory=list)

    @field_validator("template_fields")
    @classmethod
    def _unique_keys(cls, value: list[TemplateField]) -> list[TemplateField]:
        keys = [f.key for f in value]
        if len(keys) != len(set(keys)):
            raise ValueError("template field keys repeat")
        return value

    @model_serializer(mode="wrap")
    def _omit_empty(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if not self.template_fields:
            data.pop("template_fields", None)
        return data


class ProjectConfig(FrozenModel):
    project_id: ProjectId
    company_id: str = Field(pattern=COMPANY_ID_PATTERN)
    document_language: DocLanguage = DocLanguage.JA
    propagation_mode: PropagationMode = PropagationMode.MANUAL_GATE
    team_max_rounds: int = Field(default=3, ge=1)
    team_max_rounds_by_stage: dict[DocType, Annotated[int, Field(ge=1)]] = Field(
        default_factory=dict
    )
    team_token_budget: int | None = Field(default=100_000, ge=1)
    # Spec 73 section 3: a stage's own budget; the stages not named keep `team_token_budget`.
    team_token_budget_by_stage: dict[DocType, Annotated[int, Field(ge=1)]] = Field(
        default_factory=dict
    )
    # Spec 73 section 2: the first draft of a Basic or Detail Design is written in parts of
    # this many upstream items (None: in one answer, and in parts only when that answer is cut).
    draft_part_size: int | None = Field(default=None, ge=1, le=200)
    # Spec 73 section 4: "normalised" takes an evidence quote whose quotes, dashes, width,
    # spaces or line marks differ from the intake, or that is cut with "..." (exact: as before).
    evidence_match: Literal["exact", "normalised"] = "normalised"
    # Spec 44: an implementation run writes code for every slice, so it has its own budget,
    # and a slice gets this many attempts of the test writer and of the coder.
    impl_token_budget: int | None = Field(default=3_000_000, ge=1)
    # Spec 55: limits the run keeps itself, read again before every model call; None is none.
    impl_slice_token_limit: int | None = Field(default=None, ge=1)
    impl_slice_average_limit: int | None = Field(default=None, ge=1)
    impl_slice_average_window: int = Field(default=3, ge=2, le=20)
    impl_system_token_limit: int | None = Field(default=None, ge=1)
    # Spec 47 section 6.4: the ledger marks a request of the coder or a writer longer than this.
    impl_brief_limit: int = Field(default=100_000, ge=10_000)
    impl_max_attempts: int = Field(default=4, ge=1, le=10)
    # Spec 67 section 5: the most lines of what earlier slices of the run had to fix that a
    # slice's brief shows (0: none, the briefs are as before).
    impl_carry_notes: int = Field(default=5, ge=0, le=20)
    # Spec 72: the coder may change part of a file with an edit instead of the whole file, and
    # a role moves to the strong tier only when its failure changed (False: as before spec 72).
    impl_code_edits: bool = True
    impl_upgrade_on_change: bool = True
    # Spec 35: customer questions QA may ask inside one run (5 to 10); the rest are deferred.
    qa_question_budget: int = Field(default=8, ge=5, le=10)
    qa_question_budget_by_stage: dict[DocType, Annotated[int, Field(ge=5, le=10)]] = Field(
        default_factory=dict
    )
    # Spec 35: from the second review of an artifact QA sees only what changed ("delta").
    qa_scope: Literal["delta", "full"] = "delta"
    # Spec 38: from the second draft on, designers and testers return a patch ("full" rewrites).
    revision_mode: Literal["patch", "full"] = "patch"
    # Spec 15: false for project.json files written before review gates, so they run as before;
    # init-project and the dashboard write true unless asked not to.
    review_gates: bool = False
    # Spec 30: personal data and these terms are masked before each model call (true also
    # for project.json files written before the guardrails); secrets are always masked.
    pii_masking: bool = True
    masking_terms: list[Annotated[str, Field(min_length=2, max_length=80)]] = Field(
        default_factory=list, max_length=200
    )
    # Spec 45 section 6: the project's time zone (IANA name) and the clock of the IT and ST
    # steps: "auto" moves it into the working hours of that zone when the real time is outside
    # them, "real" keeps it, an ISO time with its offset fixes where it starts.
    time_zone: str = "Asia/Tokyo"
    sandbox_clock: str = "auto"
    # Spec 45 section 2: Decision Records the decision agent may make in one implementation run
    # (0 turns it off: an escalation then stops the run as before).
    autonomous_dr_limit: int = Field(default=10, ge=0, le=50)
    # Spec 63 section 2: customer answers waiting for the same documents are merged into one DR
    # before they are propagated (false: each answer is propagated on its own, as before).
    merge_answers: bool = True
    # Spec 63 section 3: the Detail Design stage reads its design for gaps before it is stored,
    # and its writers fix them in one more cycle.
    detail_readiness: bool = False
    # Spec 69 section 4: the approved lessons of the work tree go into the agents' prompts.
    lessons: bool = True

    @field_validator("time_zone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        return check_time_zone(value)

    @field_validator("sandbox_clock")
    @classmethod
    def _clock_policy(cls, value: str) -> str:
        return check_policy(value)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, data: Any) -> Any:
        """An old project.json may still hold `dashboard_roles` (spec 01); it is ignored."""
        if isinstance(data, dict) and "dashboard_roles" in data:
            return {k: v for k, v in data.items() if k != "dashboard_roles"}
        return data

    def question_budget_for(self, stage: DocType) -> int:
        """The QA question budget of one stage: its own entry, else `qa_question_budget`."""
        return self.qa_question_budget_by_stage.get(stage, self.qa_question_budget)

    def token_budget_for(self, stage: DocType) -> int | None:
        """The token budget of one stage: its own entry, else `team_token_budget` (spec 73)."""
        return self.team_token_budget_by_stage.get(stage, self.team_token_budget)

    def max_rounds_for(self, stage: DocType) -> int:
        """The round limit of one stage: its own entry, else `team_max_rounds` (spec 11 2.1)."""
        return self.team_max_rounds_by_stage.get(stage, self.team_max_rounds)


class TeamRun(FrozenModel):
    run_id: RunId
    stage: RunStage
    trigger: TeamTrigger
    status: TeamRunStatus
    rounds: int = Field(ge=0)
    issues_raised: int = Field(ge=0)
    issues_resolved: int = Field(ge=0)
    escalations: list[str] = Field(default_factory=list)
    tokens_used: int | None = Field(default=None, ge=0)
    token_budget: int | None = Field(default=None, ge=1)
    customer_questions: list[str] = Field(default_factory=list)
    resumed: int = Field(default=0, ge=0)
