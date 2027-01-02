"""Implementation stage: approved design + tests -> architect -> TDD slices -> code (spec 44).

Built so far: the architect and its gate, scaffold filling, the red/green loop of the unit
tests (44.3), code gates, review and the coder's questions (44.4), frontend files in the slices
and the system step with IT and ST (44.5). Reports follow.
"""

import datetime as dt
import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from masterba.accounts.prices import PriceStore, PriceTable
from masterba.agents.depth import depth_view
from masterba.change.lifecycle import LifecycleError, approve_dr, new_dr
from masterba.impl.agents import ArchitectDraft, SliceSplit, propose_architecture, split_slice
from masterba.impl.architecture import (
    Architecture,
    apply_split,
    assign_architecture,
    check_architecture,
    domain_model_markdown,
    path_first,
    with_first_path,
)
from masterba.impl.budget import cancel_stop
from masterba.impl.carry import CarryNote
from masterba.impl.causes import cause_lines
from masterba.impl.changes import (
    ChangePlan,
    change_set,
    plan_change,
    read_baseline,
    read_slice_plan,
    write_baseline,
    write_slice_plan,
)
from masterba.impl.code_gates import is_production, snapshot
from masterba.impl.decision import (
    DECISION_AGENT,
    GapDecision,
    decide_gap,
    merged,
    refusal,
    settleable,
)
from masterba.impl.design_scope import design_scope
from masterba.impl.env_names import complete_example, complete_readme
from masterba.impl.index import assign_code_units
from masterba.impl.ledger import RunLedger, token_split
from masterba.impl.paths import protected
from masterba.impl.readiness import Readiness, ReadinessGap, gap_escalations, with_manual
from masterba.impl.report import build_report, record_results, write_report
from masterba.impl.sandbox import Limits, Sandbox
from masterba.impl.stack import STACKS_DIR, StackProfile, conventions, load_profile
from masterba.impl.stops import ADVICE, stalled_slice, stop_class, stop_reason
from masterba.impl.tiers import ModelPicker, Role, Tier, tier_model
from masterba.impl.workspace import (
    add_context_folders,
    code_dir,
    copy_scaffold,
    refresh_lint_configs,
    refresh_scaffold_files,
    scan_workspace,
    workspace_dir,
    workspace_files,
)
from masterba.lessons.prompt import project_section
from masterba.llm import LLMError, LLMOutputError
from masterba.models import (
    BasicDesignContent,
    DecisionRecord,
    DetailDesignContent,
    DomainModel,
    Slice,
    SlicePlan,
    StackChoice,
    TeamRun,
    TestCaseItem,
    TestSpecContent,
)
from masterba.models.enums import (
    BasicDesignKind,
    CodeStage,
    DetailDesignKind,
    DocLanguage,
    DrStatus,
    DrTrigger,
    ItemStatus,
    ReviewStage,
    TeamRunStatus,
)
from masterba.models.sandbox_clock import SandboxClock
from masterba.pipeline.basic import DESIGN_DOC_ID, IT_DOC_ID, ST_DOC_ID
from masterba.pipeline.design_reading import reading_key, stored_reading, time_zone_line
from masterba.pipeline.detail import DETAIL_DOC_ID, UT_DOC_ID
from masterba.pipeline.impl_decisions import (
    charged,
    decision_ledger,
    not_propagated,
    run_tokens,
    source_run,
    unfinished_dr,
)
from masterba.pipeline.impl_readiness import READER, manual_cases, read_design, settle
from masterba.pipeline.stage import Resume, document_exists
from masterba.rendering.project import render_to_project
from masterba.review.gates import ReviewError, phase_state
from masterba.team import RecordingLLM, ResumeError, Team
from masterba.team.impl_briefs import case_line
from masterba.team.impl_context import ChangeBrief, ImplContext, SliceStats
from masterba.team.impl_loop import (
    ImplProgress,
    progress_of,
    stats_from,
)
from masterba.team.impl_migration import write_migration
from masterba.team.impl_slices import run_slices
from masterba.team.impl_system import run_system, system_stats_from
from masterba.team.loop import unusable_answer
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import LEFTOVER
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    get_code_index,
    get_config,
    get_decision_record,
    get_document,
    known_nodes,
    list_decision_records,
    save_decision_record,
    write_code_index,
)
from masterba.trace_store.git import commit_paths, git_text, restore_paths

ARCHITECT_ATTEMPTS = 3
DECISION_LINE = 240  # characters of one decision in a brief (spec 44 10.16)
DECISION_FULL = 1000  # and where the documents are compared with it (spec 49 section 2.2)
REQUIRED_DOCS = (DESIGN_DOC_ID, DETAIL_DOC_ID, UT_DOC_ID)
OPTIONAL_DOCS = (IT_DOC_ID, ST_DOC_ID)
TEST_DOCS = (UT_DOC_ID, IT_DOC_ID, ST_DOC_ID)


@dataclass(frozen=True)
class ImplResult:
    status: TeamRunStatus
    run_id: str
    profile: str
    slices: tuple[str, ...]
    done: tuple[str, ...]
    escalations: tuple[str, ...]
    tokens_used: int
    stats: dict[str, dict[str, object]] = field(default_factory=dict)
    tokens_by_model: dict[str, int] = field(default_factory=dict)
    # Spec 56: new input, input read from the cache and output, for the run and per model.
    tokens: dict[str, Any] = field(default_factory=dict)
    code_units: int = 0
    # The system step (IT and ST after the last slice); empty when it did not run.
    system: dict[str, Any] = field(default_factory=dict)
    report: str | None = None  # code/reports/RUN-####.json, relative to the project
    results_written: tuple[str, ...] = ()  # "DOC-TEST_UT-0001 v2"
    # Spec 45: the DRs the decision agent made on the way, and a gap it could not settle.
    decisions: tuple[str, ...] = ()
    known_gap: str | None = None
    # Spec 45 section 4.1: the slices the run split after a stall.
    replanned: tuple[str, ...] = ()
    # Spec 47 section 4: the gaps of the design the run stopped on before any code.
    gaps: tuple[ReadinessGap, ...] = ()


@dataclass(frozen=True)
class Inputs:
    basic: BasicDesignContent
    detail: DetailDesignContent
    cases: tuple[TestCaseItem, ...]
    versions: dict[str, int]


def load_inputs(store: ProjectStore) -> Inputs:
    """The approved documents the team builds from; a missing required one stops the stage."""
    versions: dict[str, int] = {}
    contents: dict[str, object] = {}
    for doc_id in (*REQUIRED_DOCS, *OPTIONAL_DOCS):
        if not document_exists(store, doc_id):
            if doc_id in REQUIRED_DOCS:
                raise InvalidDocumentError(f"{doc_id} does not exist; run the earlier stages first")
            continue
        doc, content = get_document(store, doc_id)
        versions[doc_id] = doc.version
        contents[doc_id] = content
    basic, detail = contents[DESIGN_DOC_ID], contents[DETAIL_DOC_ID]
    assert isinstance(basic, BasicDesignContent) and isinstance(detail, DetailDesignContent)
    cases: list[TestCaseItem] = []
    for doc_id in (UT_DOC_ID, *OPTIONAL_DOCS):
        spec = contents.get(doc_id)
        if isinstance(spec, TestSpecContent):
            cases += [c for c in spec.items if c.status is ItemStatus.ACTIVE]
    return Inputs(basic, detail, tuple(cases), versions)


def design_lines(inputs: Inputs) -> dict[str, str]:
    """One block of text per approved design item, keyed by its reference."""
    lines: dict[str, str] = {}
    for b in inputs.basic.items:
        if b.status is ItemStatus.ACTIVE:
            lines[b.item_id] = "\n".join(
                [f"{b.item_id} [{b.kind.value}] {b.name}: {b.description}", *depth_view(b)]
            )
    for d in inputs.detail.items:
        if d.status is ItemStatus.ACTIVE:
            head = f"{d.item_id} [{d.kind.value}] {d.name}: {d.spec}"
            if d.refines:
                head += f" (refines {', '.join(d.refines)})"
            lines[d.item_id] = "\n".join([head, *depth_view(d)])
    return lines


def design_links(inputs: Inputs) -> dict[str, tuple[str, ...]]:
    """Each active design item to the references it realizes (Basic) or refines (Detail)."""
    links: dict[str, tuple[str, ...]] = {}
    for b in inputs.basic.items:
        if b.status is ItemStatus.ACTIVE:
            links[b.item_id] = tuple(b.realizes)
    for d in inputs.detail.items:
        if d.status is ItemStatus.ACTIVE:
            links[d.item_id] = tuple(d.refines)
    return links


def decision_texts(store: ProjectStore) -> tuple[str, ...]:
    """One line per approved or propagated Decision Record (spec 44 10.16), each cut."""
    lines: list[str] = []
    for dr in reversed(list_decision_records(store)):  # newest first: the latest wins
        if dr.status in (DrStatus.APPROVED, DrStatus.PROPAGATED) and dr.decision:
            text = " ".join(dr.decision.split())
            lines.append(f"{dr.id}: {text[:DECISION_LINE]}")
    return tuple(lines)


def full_decisions(store: ProjectStore) -> tuple[str, ...]:
    """The decisions in force with what they were asked about, newest first."""
    return tuple(
        f"{dr.id}: {' '.join(dr.description.split())[:DECISION_LINE]} -> "
        f"{' '.join(dr.decision.split())[:DECISION_FULL]}"
        for dr in reversed(list_decision_records(store))
        if dr.status in (DrStatus.APPROVED, DrStatus.PROPAGATED) and dr.decision
    )


def decision_items(store: ProjectStore) -> dict[str, tuple[str, ...]]:
    """The items each decision in force names (spec 47 section 6.4)."""
    return {
        dr.id: tuple(dr.impacted_items)
        for dr in list_decision_records(store)
        if dr.status in (DrStatus.APPROVED, DrStatus.PROPAGATED)
    }


def scope_texts(store: ProjectStore, inputs: Inputs, lines: dict[str, str]) -> list[str]:
    """Every text that may name a route or a role (spec 45 section 5): design, cases, DRs."""
    texts = list(lines.values())
    for c in inputs.cases:
        texts += [c.precondition, c.input, *c.steps, c.expected]
    for dr in list_decision_records(store):
        if dr.status in (DrStatus.APPROVED, DrStatus.PROPAGATED):
            texts += [dr.description, dr.decision or ""]
    return texts


def api_texts(inputs: Inputs, lines: dict[str, str]) -> list[str]:
    """The texts of the `api` items of the Detail Design (spec 45 section 5)."""
    return [
        lines[d.item_id]
        for d in inputs.detail.items
        if d.kind is DetailDesignKind.API and d.item_id in lines
    ]


def documents_view(inputs: Inputs, lines: dict[str, str]) -> str:
    basic = [v for k, v in lines.items() if k.startswith(DESIGN_DOC_ID)]
    detail = [v for k, v in lines.items() if k.startswith(DETAIL_DOC_ID)]
    cases = [
        f"{c.test_id} [{c.level.value}] verifies {', '.join(c.verifies)}: {c.expected}"
        for c in inputs.cases
    ]
    return (
        "<basic_design>\n" + "\n".join(basic) + "\n</basic_design>\n\n"
        "<detail_design>\n" + "\n".join(detail) + "\n</detail_design>\n\n"
        "<test_cases>\n" + "\n".join(cases) + "\n</test_cases>"
    )


def check_review(store: ProjectStore) -> None:
    """Raise when the detail phase is in review: its documents are not approved yet."""
    if get_config(store).review_gates and phase_state(store, ReviewStage.DETAIL) == "in_review":
        raise ReviewError(
            "the detail phase is in review; approve it first: masterba review approve "
            f"--project {store.project_id} --stage {ReviewStage.DETAIL.value} --by NAME"
        )


def check_start(store: ProjectStore) -> None:
    """Raise when the stage may not start: detail phase in review, or code already generated."""
    check_review(store)
    if get_code_index(store).units:
        raise InvalidDocumentError(
            "this project already has code; a change goes through a Decision Record"
        )


class NothingToRerunError(InvalidDocumentError):
    """The Decision Record changed nothing the code is built from."""


@dataclass(frozen=True)
class StoppedRun:
    """The newest `CODE` run that escalated (spec 44 section 10.3): what a DR can continue."""

    run_id: str
    upstream: dict[str, int]
    plan: SlicePlan
    done: tuple[str, ...]


def stopped_run(store: ProjectStore) -> StoppedRun | None:
    for path in sorted((store.path / "runs").glob("RUN-????/team-summary.json"), reverse=True):
        summary = json.loads(path.read_text(encoding="utf-8"))
        checkpoint = path.parent / "checkpoint.json"
        if summary.get("stage") != "CODE" or not checkpoint.is_file():
            continue
        if summary.get("status") not in {"escalated", "waiting_for_input"}:
            return None  # a later run ended some other way
        data = json.loads(checkpoint.read_text(encoding="utf-8"))
        drafts = data.get("drafts") or {}
        if "slice_plan" not in drafts:
            return None
        done = (drafts.get("progress") or {}).get("done") or []
        return StoppedRun(
            str(summary["run_id"]),
            dict(data.get("upstream") or {}),
            SlicePlan.model_validate(drafts["slice_plan"]),
            tuple(done),
        )
    return None


def plan_dr(store: ProjectStore, dr_id: str) -> ChangePlan:
    """The slices a propagated DR affects (spec 44 sections 10.1 and 10.3); refuses if it cannot."""
    dr = get_decision_record(store, dr_id)
    if dr.status is not DrStatus.PROPAGATED:
        raise InvalidDocumentError(
            f"{dr_id} is {dr.status.value}; only a propagated DR can be applied"
        )
    baseline, plan = read_baseline(store), read_slice_plan(store)
    if baseline is not None and plan is not None and get_code_index(store).units:
        upstream = baseline.upstream
    else:
        stopped = stopped_run(store)
        if stopped is None:
            raise InvalidDocumentError(
                "this project has no finished code run; run `masterba run impl`"
            )
        upstream, plan = stopped.upstream, stopped.plan
    found = change_set(store, upstream, (*REQUIRED_DOCS, *OPTIONAL_DOCS))
    return plan_change(dr_id, plan, found)


def _checked_change(store: ProjectStore, dr_id: str, *, stopped: bool = False) -> ChangePlan:
    change = plan_dr(store, dr_id)
    if change.uncovered:
        raise InvalidDocumentError(
            f"{dr_id} adds items no slice covers ({', '.join(change.uncovered)}); "
            "the architect does not re-plan yet"
        )
    if change.nothing and not stopped:
        raise NothingToRerunError(f"{dr_id} changed no design item or test case of the code")
    return change


def start_problem(store: ProjectStore) -> str | None:
    """Why `run impl` cannot start now (missing documents included), or None when it can."""
    missing = [d for d in REQUIRED_DOCS if not document_exists(store, d)]
    if missing:
        return f"{', '.join(missing)} does not exist; run the earlier stages first"
    try:
        check_start(store)
    except (InvalidDocumentError, ReviewError) as error:
        return str(error)
    return None


def stack_of(store: ProjectStore) -> str:
    """The profile id in `code/stack.json`; an error before the first run."""
    path = code_dir(store.path) / "stack.json"
    if not path.is_file():
        raise InvalidDocumentError("no stack chosen; pass --stack (e.g. nestjs-react)")
    return StackChoice.model_validate_json(path.read_text(encoding="utf-8")).profile


def _stack(
    store: ProjectStore, stacks_dir: Path, choice: StackChoice | None
) -> tuple[StackProfile, StackChoice]:
    path = code_dir(store.path) / "stack.json"
    if choice is None:
        if not path.is_file():
            raise InvalidDocumentError("no stack chosen; pass --stack (e.g. nestjs-react)")
        choice = StackChoice.model_validate_json(path.read_text(encoding="utf-8"))
    profile = load_profile(stacks_dir, choice.profile)
    return profile, profile.resolve(choice)


def _take_leftover(
    root: Path, workspace: Path, profile: StackProfile, kept_in: Path
) -> dict[str, str | None]:
    """Put the workspace back to its last commit; the files that differed, None for a deleted one.

    They stay on disk until they were tried, so a second stop before that does not lose them
    (spec 47 section 6.20).
    """
    left = snapshot(workspace, workspace_files(workspace))
    restore_paths(root, [workspace])
    saved = snapshot(workspace, workspace_files(workspace))
    before = json.loads(kept_in.read_text(encoding="utf-8")) if kept_in.is_file() else {}
    changed = {p: left.get(p) for p in {*left, *saved} if left.get(p) != saved.get(p)}
    found: dict[str, str | None] = {
        p: text
        for p, text in sorted({**before, **changed}.items())
        if text != saved.get(p) and not protected(profile, p)
    }
    if found:
        _write_json(kept_in, found)
    else:
        kept_in.unlink(missing_ok=True)
    return found


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


# Commits of the workspace that do not end a slice or a run: their files are not reviewed yet.
_IN_PROGRESS = "system fixes in progress "
_REFRESH = "refresh lint configuration "


def _review_base(root: Path, workspace: Path, profile: StackProfile) -> dict[str, str] | None:
    """The files at the last commit before the system step's own (spec 47 section 6.11).

    None when the step has no commit yet: its review then starts from the workspace as it is.
    """
    log = git_text(["log", "--format=%H%x09%s", "--", str(workspace)], root) or ""
    base, open_fixes = "", False
    for line in log.splitlines():
        commit, _, subject = line.partition("\t")
        text = subject.partition("): ")[2]
        if not text.startswith((_IN_PROGRESS, _REFRESH)):
            base = commit
            break
        open_fixes = open_fixes or text.startswith(_IN_PROGRESS)
    if not base or not open_fixes:
        return None
    changed = git_text(
        ["diff", "--no-renames", "--name-only", "-z", "--relative", base, "HEAD", "--", "."],
        workspace,
    )
    files = snapshot(workspace, workspace_files(workspace))
    for rel in filter(None, (changed or "").split("\0")):
        if protected(profile, rel):
            continue
        old = git_text(["show", f"{base}:./{rel}"], workspace)
        if old is None:
            files.pop(rel, None)
        else:
            files[rel] = old
    return files


def _all_built(saved: Mapping[str, Any]) -> bool:
    """True when the checkpoint has a slice plan and every slice of it is done."""
    if "slice_plan" not in saved:
        return False
    plan = SlicePlan.model_validate(saved["slice_plan"])
    done = ImplProgress.model_validate(saved.get("progress") or {}).done
    return {s.id for s in plan.slices} <= set(done)


def _architect(
    team: Team,
    ledger: RunLedger,
    picker: ModelPicker,
    inputs: Inputs,
    lines: dict[str, str],
    profile: StackProfile,
    stack_conventions: str,
    tokens_by_model: dict[str, int],
    tokens_by_role: dict[str, int],
    frontend: bool = True,
) -> tuple[Architecture | None, list[str]]:
    view = documents_view(inputs, lines)
    detail_items = list(inputs.detail.items)
    task = team.add_task("domain model and slice plan", "architect")
    team.set_status(task, TaskStatus.IN_PROGRESS)
    feedback: list[str] = []
    for _ in range(ARCHITECT_ATTEMPTS):
        team.begin_round()
        team.set_budget(get_config(team.store).impl_token_budget)  # spec 55 section 4
        if team.budget_exhausted():
            return None, [f"token budget exhausted ({team.tokens_used}/{team.token_budget})"]
        model, llm = picker.llm(Role.ARCHITECT)
        try:
            result = propose_architecture(
                RecordingLLM(ledger.wrap(llm, Role.ARCHITECT.value, model), team),
                documents=view,
                conventions=stack_conventions,
                feedback=feedback,
            )
        except LLMOutputError as error:
            spent = error.input_tokens + error.output_tokens
            team.charge(spent)
            tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
            tokens_by_role["architect"] = tokens_by_role.get("architect", 0) + spent
            feedback = [f"{unusable_answer(error)}; call the tool with the full structure"]
            continue
        spent = result.input_tokens + result.output_tokens
        team.charge(spent)
        tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
        tokens_by_role["architect"] = tokens_by_role.get("architect", 0) + spent
        draft: ArchitectDraft = result.value
        architecture, errors = assign_architecture(draft)
        if architecture is not None:
            errors = check_architecture(
                architecture,
                detail_items=detail_items,
                test_cases=inputs.cases,
                known_refs=set(lines),
                reserved_contexts=profile.workspace.reserved_contexts,
                basic_items=inputs.basic.items,
                frontend=frontend,
            )
        if not errors and architecture is not None:
            screens = [i.item_id for i in inputs.basic.items if i.kind is BasicDesignKind.SCREEN]
            architecture = path_first(architecture, draft.first_path, screens if frontend else [])
            team.set_status(task, TaskStatus.DONE)
            team.post(
                "architect",
                "team",
                MessageType.DONE,
                None,
                f"{len(architecture.model.contexts)} context(s), "
                f"{len(architecture.plan.slices)} slice(s) ({model})",
            )
            return architecture, []
        feedback = errors
        ledger.refused(Role.ARCHITECT.value)
        team.post("gate", "architect", MessageType.FEEDBACK, None, "; ".join(errors)[:2000])
    return None, [
        f"the architect's plan failed its gate {ARCHITECT_ATTEMPTS} times: "
        + "; ".join(feedback[:5])
    ]


@dataclass(frozen=True)
class Split:
    """Re-plan a stalled slice on resume (spec 45 section 4.1): which one, and why it stopped."""

    slice_id: str
    reason: str


def split_brief(
    architecture: Architecture,
    split: Split,
    lines: Mapping[str, str],
    cases: Sequence[TestCaseItem] = (),
) -> str:
    """What the architect sees to split one slice: the stop, the slice, its lines, the plan."""
    item = next(s for s in architecture.plan.slices if s.id == split.slice_id)
    elements = {e.ref: e for e in architecture.model.elements()}
    held = [f"- {ref}: {lines.get(ref, '')}".rstrip(": ") for ref in item.design_refs]
    texts = {c.test_id: case_line(c) for c in cases}
    held += [f"- {texts.get(tc, tc)}" for tc in item.test_ids]
    shown = [
        f"- {ref} ({elements[ref].kind.value} {elements[ref].name})"
        for ref in item.domain_refs
        if ref in elements
    ]
    others = [
        f"- {s.id} {s.title} (depends on {', '.join(s.depends_on) or 'nothing'})"
        for s in architecture.plan.slices
        if s.id != item.id
    ]
    return (
        f"## Why the slice stopped\n\n{split.reason}\n\n"
        f"## The slice\n\n{item.id} {item.title}; depends on "
        f"{', '.join(item.depends_on) or 'nothing'}\n\n"
        "### Its design items and test cases\n\n" + "\n".join(held) + "\n\n"
        "### Its domain elements\n\n" + ("\n".join(shown) or "- (none)") + "\n\n"
        "## The other slices\n\n" + ("\n".join(others) or "- (none)")
    )


def _split(
    team: Team,
    ledger: RunLedger,
    picker: ModelPicker,
    architecture: Architecture,
    split: Split,
    lines: dict[str, str],
    cases: Sequence[TestCaseItem],
    stack_conventions: str,
    tokens_by_model: dict[str, int],
    tokens_by_role: dict[str, int],
) -> tuple[SlicePlan | None, list[str]]:
    """Ask the architect to split a stalled slice, checked by code (spec 45 section 4.1)."""
    if split.slice_id not in {s.id for s in architecture.plan.slices}:
        return None, [f"the re-plan names {split.slice_id}, which is not in the slice plan"]
    brief = split_brief(architecture, split, lines, cases)
    task = team.add_task(f"re-plan {split.slice_id}", "architect")
    team.set_status(task, TaskStatus.IN_PROGRESS)
    feedback: list[str] = []
    for _ in range(ARCHITECT_ATTEMPTS):
        team.begin_round()
        team.set_budget(get_config(team.store).impl_token_budget)  # spec 55 section 4
        if team.budget_exhausted():
            return None, [f"token budget exhausted ({team.tokens_used}/{team.token_budget})"]
        model, llm = picker.llm(Role.ARCHITECT)
        try:
            result = split_slice(
                RecordingLLM(ledger.wrap(llm, Role.ARCHITECT.value, model), team),
                brief=brief,
                conventions=stack_conventions,
                feedback=feedback,
            )
        except LLMOutputError as error:
            spent = error.input_tokens + error.output_tokens
            team.charge(spent)
            tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
            tokens_by_role["architect"] = tokens_by_role.get("architect", 0) + spent
            feedback = [f"{unusable_answer(error)}; call the tool with the full structure"]
            continue
        spent = result.input_tokens + result.output_tokens
        team.charge(spent)
        tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
        tokens_by_role["architect"] = tokens_by_role.get("architect", 0) + spent
        answer: SliceSplit = result.value
        plan, errors = apply_split(architecture.plan, split.slice_id, answer)
        if plan is not None:
            team.set_status(task, TaskStatus.DONE)
            parts = [
                s.id for s in plan.slices if s.id not in {i.id for i in architecture.plan.slices}
            ]
            team.post(
                "architect",
                "team",
                MessageType.DONE,
                None,
                f"{split.slice_id} split into {', '.join(parts)} ({model}): {answer.rationale}"[
                    :2000
                ],
            )
            return plan, []
        feedback = errors
        ledger.refused(Role.ARCHITECT.value)
        team.post("gate", "architect", MessageType.FEEDBACK, None, "; ".join(errors)[:2000])
    return None, [
        f"no progress: the re-plan of {split.slice_id} failed its check {ARCHITECT_ATTEMPTS} "
        "times: " + "; ".join(feedback[:5])
    ]


def _drifted(then: dict[str, int], now: dict[str, int]) -> bool:
    """Whether the inputs changed. The test specs are written by the runs themselves (results,
    spec 44 10.32 and 10.34), so their versions do not count."""

    def keep(docs: dict[str, int]) -> dict[str, int]:
        return {k: v for k, v in docs.items() if not k.startswith("DOC-TEST_")}

    return keep(then) != keep(now)


def _escalate(
    team: Team,
    ledger: RunLedger,
    reasons: Sequence[str],
    failures: Mapping[str, str] | None = None,
) -> None:
    """Escalate and write the class of the stop with its evidence (spec 47 section 3)."""
    team.escalate(list(reasons))
    causes = list(cause_lines(failures or {}))
    for text in reasons:
        ledger.stopped(stop_class(text), "; ".join(causes) or text, text)


def _without_lost_dr(
    store: ProjectStore, drafts: dict[str, dict[str, Any]], known: Collection[str]
) -> dict[str, dict[str, Any]] | None:
    """The drafts without a DR the project no longer has, or None when they name none.

    The checkpoint is not in git: a tree put back to before a DR keeps a checkpoint that applies
    it (spec 47 section 4). `known` are the item references and test case ids there are.
    """
    progress = ImplProgress.model_validate(drafts.get("progress") or {})
    dr_id = str(progress.change.get("dr_id") or "")
    if not dr_id or "slice_plan" not in drafts:
        return None
    if dr_id in {dr.id for dr in list_decision_records(store)}:
        return None
    plan = SlicePlan.model_validate(drafts["slice_plan"])
    built = {*progress.done, *progress.change.get("redo", [])}
    slices = [
        s.model_copy(
            update={
                "design_refs": [r for r in s.design_refs if r in known] or s.design_refs,
                "test_ids": [t for t in s.test_ids if t in known],
            }
        )
        for s in plan.slices
    ]
    readiness = progress.readiness
    progress = progress.model_copy(
        update={
            "change": {},
            "green": {},
            "done": [s.id for s in slices if s.id in built],
            "readiness": readiness and readiness.model_copy(update={"settled": False}),
        }
    )
    return {
        **drafts,
        "progress": progress.model_dump(mode="json"),
        "slice_plan": plan.model_copy(update={"slices": slices}).model_dump(mode="json"),
    }


def _open(
    store: ProjectStore,
    upstream: dict[str, int],
    resume: Resume | None,
    trigger: str = "initial",
    adopt: bool = False,
    known: Collection[str] = (),
) -> tuple[Team, dict[str, dict[str, Any]]]:
    """Open or reopen the run; `adopt` takes the new document versions (a DR, section 10.3)."""
    config = get_config(store)
    if resume is None:
        team = Team.open(
            store,
            CodeStage.CODE,
            max_rounds=10_000,
            token_budget=config.impl_token_budget,
            trigger=trigger,
        )
        team.upstream = dict(upstream)
        return team, {}
    team, checkpoint = Team.reopen(
        store,
        CodeStage.CODE,
        resume.run_id,
        10_000,
        config.impl_token_budget,
        allow_done=resume.reopen_system,
    )
    drafts = {k: v for k, v in checkpoint.drafts.items() if v is not None}
    restored = _without_lost_dr(store, drafts, known)
    if adopt or restored is not None:
        team.upstream = dict(upstream)
    elif _drifted(checkpoint.upstream, upstream):
        raise ResumeError(
            f"the inputs of {resume.run_id} changed since it ran "
            f"(then {checkpoint.upstream}, now {upstream}); start a new run"
        )
    return team, restored or drafts


def run_impl(
    store: ProjectStore,
    picker: ModelPicker,
    sandbox: Sandbox,
    *,
    stack: StackChoice | None = None,
    stacks_dir: Path = STACKS_DIR,
    resume: Resume | None = None,
    limits: Limits | None = None,
    templates_root: Path | None = None,
    from_dr: str | None = None,
    split: Split | None = None,
    before_open: Callable[[], None] | None = None,
    settled: bool = False,
) -> ImplResult:
    """Run the implementation team; commits per green slice and once at the end.

    `from_dr` applies a propagated Decision Record to existing code: only the affected slices
    run (spec 44 section 10.1). A resumed run that was started that way continues as one.

    `before_open` runs after the cheap checks and before a run is opened or resumed; what it
    raises stops the stage with nothing written (the preflight of spec 47 section 3).

    `settled` resumes a run that stopped on gaps of the design after they were answered (spec 47
    section 4): it takes the new document versions and does not stop on them again.

    A run that reaches `done` writes its report and the test results as new versions of the
    test specifications, rendered when `templates_root` is given.
    """
    stopped: StoppedRun | None = None
    if from_dr is not None and resume is None and read_baseline(store) is None:
        stopped = stopped_run(store)  # spec 44 section 10.3: a DR for a run that escalated
        if stopped is None:
            raise InvalidDocumentError(
                "this project has no finished code run; run `masterba run impl`"
            )
        resume = Resume(stopped.run_id)
    if from_dr is None and resume is None:
        check_start(store)
    else:
        check_review(store)
    profile, choice = _stack(store, stacks_dir, stack)
    inputs = load_inputs(store)
    lines = design_lines(inputs)
    config = get_config(store)
    stack_conventions = conventions(stacks_dir, profile.id) + time_zone_line(store)  # spec 49 3
    lessons = project_section(store, "CODE", "coder")  # spec 69 section 4
    if lessons:
        stack_conventions = f"{stack_conventions}\n\n{lessons}"
    change: ChangePlan | None = None
    if from_dr is not None and resume is None:
        change = _checked_change(store, from_dr)
    elif stopped is not None and from_dr is not None:
        change = _checked_change(store, from_dr, stopped=True)
    if before_open is not None:
        before_open()
    team, saved = _open(
        store,
        inputs.versions,
        resume,
        from_dr or "initial",
        adopt=stopped is not None or settled,
        known={*lines, *(c.test_id for c in inputs.cases)},
    )
    if resume is not None and stopped is None and team.trigger.startswith("DR-"):
        from_dr = team.trigger
        change = _checked_change(store, from_dr)
    ledger = RunLedger(team.run_dir)
    code = code_dir(store.path)
    workspace = workspace_dir(store.path)
    stack_path = code / "stack.json"

    def commit(paths: Sequence[Path], message: str) -> None:
        commit_paths(store.root, list(paths), f"code({store.project_id}): {message}")

    leftover: dict[str, str | None] = {}
    if resume is not None and workspace.exists():
        # spec 44 section 10.2: the half-written slice of the stopped run is not kept
        if _all_built(saved):  # spec 47 section 6.10: the system step tries what a killed run left
            leftover = _take_leftover(store.root, workspace, profile, team.run_dir / LEFTOVER)
        else:
            (team.run_dir / LEFTOVER).unlink(missing_ok=True)
            restore_paths(store.root, [workspace])
        refreshed = refresh_lint_configs(stacks_dir / profile.id, workspace)
        refreshed += refresh_scaffold_files(
            stacks_dir / profile.id, workspace, profile.workspace.refresh
        )
        if refreshed:
            commit([workspace], f"{_REFRESH}{team.run_id}")

    tokens_by_model: dict[str, int] = {}
    saved_progress = ImplProgress.model_validate(saved.get("progress") or {})
    tokens_by_role: dict[str, int] = dict(saved_progress.tokens_by_role)
    readiness = saved_progress.readiness
    if readiness is not None and (settled or from_dr is not None):
        readiness = readiness.model_copy(update={"settled": True})
    elif readiness is None and from_dr is not None and resume is None:
        # a DR on finished code: the design was read by the run that built it
        readiness = Readiness(gaps=[], settled=True, manual=manual_cases(store))
    elif readiness is None and from_dr is None and split is None:
        design = "\n".join(lines.values())
        decisions = full_decisions(store)
        kept = stored_reading(
            store, reading_key(design, inputs.cases, stack_conventions, decisions)
        )
        reasons: list[str] = []
        if kept is not None:  # spec 63 section 3.3: read at the end of the Detail Design
            readiness, read_by = kept
            team.post(
                READER,
                "team",
                MessageType.DONE,
                None,
                f"the design was read by {read_by} at the end of the Detail Design and has not "
                f"changed: {len(readiness.gaps)} gap(s), {len(readiness.manual)} manual case(s)",
            )
        else:
            readiness, reasons = read_design(
                team,
                ledger,
                picker,
                design=design,
                cases=inputs.cases,
                conventions=stack_conventions,
                decisions=decisions,
                known=set(lines),
                tokens_by_model=tokens_by_model,
                tokens_by_role=tokens_by_role,
            )
        stops = readiness is None or bool(readiness.open_gaps)
        if stops and not stack_path.is_file():  # the resume reads its stack from here
            _write_json(stack_path, choice.model_dump(mode="json"))
            commit([stack_path], f"stack {team.run_id} ({profile.id})")
        if readiness is None:
            _escalate(team, ledger, reasons)
            run = team.finish(TeamRunStatus.ESCALATED)
            return _result(team, run, profile, None, [], {}, tokens_by_model)
    if readiness is not None and readiness.open_gaps and _all_built(saved):
        # the tests judge the choices of finished code; a gap that fails them stops the run
        readiness = readiness.model_copy(update={"settled": True})
    if readiness != saved_progress.readiness:
        update = {"readiness": readiness, "tokens_by_role": tokens_by_role}
        saved_progress = saved_progress.model_copy(update=update)
        if from_dr is None:  # a DR run saves its first checkpoint with its plan and its change
            drafts: dict[str, BaseModel | None] = {"progress": saved_progress}
            if "domain_model" in saved and "slice_plan" in saved:
                drafts["domain_model"] = DomainModel.model_validate(saved["domain_model"])
                drafts["slice_plan"] = SlicePlan.model_validate(saved["slice_plan"])
            team.save_checkpoint(drafts, {})
    if readiness is not None and readiness.open_gaps:
        _escalate(team, ledger, gap_escalations(readiness))
        run = team.finish(TeamRunStatus.ESCALATED)
        result = _result(team, run, profile, None, saved_progress.done, {}, tokens_by_model)
        return replace(result, gaps=tuple(readiness.open_gaps))
    manual = readiness.reasons() if readiness else {}
    all_cases = inputs.cases
    inputs = replace(inputs, cases=tuple(c for c in all_cases if c.test_id not in manual))
    if "domain_model" in saved and "slice_plan" in saved:
        architecture = Architecture(
            DomainModel.model_validate(saved["domain_model"]),
            change.plan
            if stopped is not None and change is not None
            else SlicePlan.model_validate(saved["slice_plan"]),
        )
    elif change is not None:  # a new DR run keeps the model and takes the refreshed plan
        architecture = Architecture(
            DomainModel.model_validate_json(
                (code / "domain-model.json").read_text(encoding="utf-8")
            ),
            change.plan,
        )
    else:
        found, reasons = _architect(
            team,
            ledger,
            picker,
            inputs,
            lines,
            profile,
            stack_conventions,
            tokens_by_model,
            tokens_by_role,
            choice.options.get("frontend", "react") != "none",
        )
        if found is None:
            _escalate(team, ledger, reasons)
            run = team.finish(TeamRunStatus.ESCALATED)
            return _result(team, run, profile, None, [], {}, tokens_by_model)
        architecture = found
        _write_json(stack_path, choice.model_dump(mode="json"))
        _write_json(code / "domain-model.json", architecture.model.model_dump(mode="json"))
        (code / "domain-model.md").write_text(
            domain_model_markdown(architecture.model, architecture.plan), encoding="utf-8"
        )
        copy_scaffold(stacks_dir / profile.id, workspace)
        add_context_folders(workspace, profile, architecture.model)
        plan_file = write_slice_plan(store, architecture.plan)
        commit(
            [
                stack_path,
                code / "domain-model.json",
                code / "domain-model.md",
                plan_file,
                workspace,
            ],
            f"domain model {team.run_id} ({profile.id}, {len(architecture.model.contexts)} "
            f"contexts, {len(architecture.plan.slices)} slices)",
        )
    done, stats = stats_from(saved.get("progress"))
    green = dict(saved_progress.green)
    brief: ChangeBrief | None = None
    if change is not None and not saved:
        done = [i.id for i in architecture.plan.slices if i.id not in change.affected]
        brief = ChangeBrief(
            change.changed_tests, change.notes, frozenset(change.affected), from_dr or ""
        )
    elif stopped is not None and change is not None:
        built = {*done, str(green.get("slice", ""))}  # a stop may have left one more green
        redo = frozenset(built & set(change.affected))
        done = [i for i in done if i not in change.affected]
        brief = ChangeBrief(change.changed_tests, change.notes, redo, from_dr or "")
        if green.get("slice") in redo:
            green = {}
    elif saved_progress.change:
        brief = ChangeBrief.from_json(saved_progress.change)
    elif change is not None:  # a DR run resumed from before the change was kept in the checkpoint
        brief = ChangeBrief(
            change.changed_tests, change.notes, frozenset(change.affected), from_dr or ""
        )
    system = system_stats_from(saved_progress.system)
    for kept_of in (system.results, system.failures):
        for tc in manual:
            kept_of.pop(tc, None)
    system_done = saved_progress.system_done and not (resume is not None and resume.reopen_system)
    replanned = tuple(saved_progress.replanned)
    if split is not None:
        if resume is None or split.slice_id in done:
            raise InvalidDocumentError(f"{split.slice_id} can only be re-planned on a resume")
        green = {}
        plan, reasons = _split(
            team,
            ledger,
            picker,
            architecture,
            split,
            lines,
            inputs.cases,
            stack_conventions,
            tokens_by_model,
            tokens_by_role,
        )
        if plan is None:
            _escalate(team, ledger, reasons)
            run = team.finish(TeamRunStatus.ESCALATED)
            result = _result(team, run, profile, architecture, done, stats, tokens_by_model)
            return replace(result, replanned=replanned)
        architecture = Architecture(architecture.model, plan, architecture.left_out)
        stats.pop(split.slice_id, None)
        replanned = (*replanned, split.slice_id)

    def save(progress: ImplProgress) -> None:
        drafts = {"domain_model": architecture.model, "slice_plan": architecture.plan}
        team.save_checkpoint({**drafts, "progress": progress}, {})

    def checkpoint(item: Slice, all_stats: dict[str, SliceStats]) -> None:
        commit([workspace], f"checkpoint {team.run_id} {item.id}")
        save(progress_of(done, all_stats, system.progress(), system_done, context))

    if choice.options.get("frontend", "react") != "none":
        screens = [i.item_id for i in inputs.basic.items if i.kind is BasicDesignKind.SCREEN]
        architecture = replace(architecture, plan=with_first_path(architecture.plan, screens))

    context = ImplContext(
        team=team,
        picker=picker,
        sandbox=sandbox,
        profile=profile,
        workspace=workspace,
        architecture=architecture,
        cases={c.test_id: c for c in inputs.cases},
        design_lines=lines,
        conventions=stack_conventions,
        checkpoint=checkpoint,
        max_attempts=config.impl_max_attempts,
        limits=replace(
            limits or Limits(),
            clock=SandboxClock(config.sandbox_clock, config.time_zone),
        ),
        stats=stats,
        tokens_by_model=tokens_by_model,
        language=config.document_language,
        frontend=choice.options.get("frontend", "react") != "none",
        results=dict(saved_progress.results),
        coverage=dict(saved_progress.coverage),
        tokens_by_role=tokens_by_role,
        change=brief,
        decisions=decision_texts(store),
        decision_items=decision_items(store),
        brief_limit=config.impl_brief_limit,
        scope=design_scope(
            scope_texts(store, replace(inputs, cases=all_cases), lines), api_texts(inputs, lines)
        ),
        links=design_links(inputs),
        replanned=replanned,
        readiness=readiness,
        smoke=saved_progress.smoke,
        green=green,
        waiting=dict(saved_progress.waiting),
        handed={k: list(v) for k, v in saved_progress.handed.items()},
        carried=[CarryNote.from_json(n) for n in saved_progress.carried],
        carry_limit=config.impl_carry_notes,
        code_edits=config.impl_code_edits,
        upgrade_on_change=config.impl_upgrade_on_change,
        leftover=leftover,
        calls=ledger,
    )
    save(progress_of(done, stats, system.progress(), system_done, context))
    system_ran = False
    try:
        escalations = run_slices(context, done)
        if not escalations and not system_done:
            system_ran = True
            context.review_base = _review_base(store.root, workspace, profile)
            escalations = run_system(context, system)
    except LLMError as error:  # it ends the command, not the run; the stop is counted all the same
        ledger.stopped(stop_class(str(error)), str(error), str(error))
        raise
    if system_ran:
        system_done = not escalations
        if system_done:  # spec 49 section 4: the system starts with what its README says
            sources = [p for p in workspace_files(workspace) if is_production(profile, p)]
            complete_example(workspace, sources)
            complete_readme(workspace, sources)
            write_migration(context, system)  # spec 50 section 3
        save(progress_of(done, stats, system.progress(), system_done, context))
        if system_done:
            commit([workspace], f"system tests {team.run_id}")
        else:
            # spec 44 10.7: the coder's fixes survive the restore of the next resume
            commit([workspace], f"{_IN_PROGRESS}{team.run_id}")
    if escalations:
        _escalate(team, ledger, escalations, system.failures if system_ran else {})
        run = team.finish(TeamRunStatus.ESCALATED)
        result = _result(team, run, profile, architecture, done, stats, context.tokens_by_model)
        return replace(result, system=system.as_dict(), replanned=replanned)
    index = assign_code_units(get_code_index(store), scan_workspace(workspace, profile))
    index_path = write_code_index(store, index)
    run_at = dt.datetime.now(dt.UTC).replace(microsecond=0)
    # with the cases that turned out to be manual during the run (spec 47 section 4)
    manual = context.readiness.reasons() if context.readiness else manual
    results = with_manual(context.results, manual)
    report = build_report(
        store,
        run_id=team.run_id,
        profile=profile,
        choice=choice,
        architecture=architecture,
        cases=all_cases,
        index=index,
        results=results,
        coverage=context.coverage,
        stats={k: v.as_dict() for k, v in stats.items()},
        system=system.as_dict(),
        tokens_by_model=context.tokens_by_model,
        tokens_by_role=context.tokens_by_role,
        run_at=run_at,
        trigger=team.trigger,
        replanned=replanned,
        prices=work_tree_prices(store),
    )
    report_file = write_report(store, report)
    baseline_file = write_baseline(store, team.run_id, inputs.versions)
    paths = [index_path, workspace, report_file, baseline_file]
    if brief is not None or replanned:
        paths.append(write_slice_plan(store, architecture.plan))
    if brief is not None:
        message = f"change {team.run_id} for {brief.dr_id} ({len(brief.redo)} slices re-run)"
    else:
        message = f"implement {team.run_id} ({profile.id}, {len(architecture.plan.slices)} slices)"
    commit(paths, message)
    test_docs = [d for d in TEST_DOCS if d in inputs.versions]
    recorded = record_results(store, test_docs, results, team.run_id, run_at)
    if templates_root is not None:
        for doc_id, version in recorded:
            render_to_project(store, doc_id, templates_root, version=version)
    run = team.finish(TeamRunStatus.DONE)
    result = _result(team, run, profile, architecture, done, stats, context.tokens_by_model)
    return ImplResult(
        **{
            **result.__dict__,
            "code_units": len(index.units),
            "system": system.as_dict(),
            "report": str(report_file.relative_to(store.path)),
            "results_written": tuple(f"{d} v{v}" for d, v in recorded),
            "replanned": replanned,
        }
    )


def impl_summary(result: ImplResult) -> dict[str, Any]:
    """The run as plain data: the CLI prints it and the API returns it as the job result."""
    return {
        "stage": "CODE",
        "status": result.status.value,
        "run_id": result.run_id,
        "profile": result.profile,
        "slices": list(result.slices),
        "done": list(result.done),
        "escalations": list(result.escalations),
        "tokens_used": result.tokens_used,
        "tokens_by_model": result.tokens_by_model,
        "tokens": result.tokens,
        "slice_stats": result.stats,
        "code_units": result.code_units,
        "system": result.system,
        "report": result.report,
        "results_written": list(result.results_written),
        "decisions": list(result.decisions),
        "known_gap": result.known_gap,
        "replanned": list(result.replanned),
        **_stop(result),
    }


def _stop(result: ImplResult) -> dict[str, str]:
    """Spec 45 section 4: the reason of a stopped run and what a person can do about it."""
    if result.status is not TeamRunStatus.ESCALATED:
        return {}
    reason = stop_reason(result.escalations, result.known_gap)
    return {
        "stop_reason": reason,
        "stop_class": stop_class(result.escalations[0]) if result.escalations else "unknown",
        "advice": ADVICE[reason],
    }


# Spec 45 section 2: what the decision agent sees of the run that stopped.
RUN_CONTEXT_MESSAGES = 12
RUN_CONTEXT_LOGS = 3
_LOG_KINDS = ("green-run", "code-gates", "red-run", "system-", "coder-files")


def run_context(store: ProjectStore, run_id: str) -> list[str]:
    """The last team messages and failure logs of a run, as the decision agent reads them."""
    out: list[str] = []
    run_dir = store.path / "runs" / run_id
    mailbox = run_dir / "mailbox.json"
    if mailbox.is_file():
        messages = json.loads(mailbox.read_text(encoding="utf-8"))
        for m in messages[-RUN_CONTEXT_MESSAGES:]:
            out.append(f"{m.get('sender')} -> {m.get('to')} ({m.get('type')}): {m.get('body')}")
    transcripts = run_dir / "transcripts"
    if transcripts.is_dir():
        logs = sorted(p for p in transcripts.iterdir() if any(k in p.name for k in _LOG_KINDS))
        for path in logs[-RUN_CONTEXT_LOGS:]:
            text = path.read_text(encoding="utf-8", errors="replace")
            out.append(f"{path.name}:\n{text[-3000:]}")
    return out


def _gap_dr(store: ProjectStore, decision: GapDecision, source: str) -> DecisionRecord:
    """Record the agent's decision as an approved `design_gap` DR (spec 45 section 2)."""
    dr = new_dr(store, DrTrigger.DESIGN_GAP, decision.description, decision.items)
    approved, _ = approve_dr(
        store, dr.id, DECISION_AGENT, decision.decision, rationale=decision.rationale
    )
    sourced = approved.model_copy(update={"source": source})
    save_decision_record(store, sourced, "record the source of")
    return sourced


def _carry_dr(store: ProjectStore, gaps: Sequence[ReadinessGap], source: str) -> DecisionRecord:
    """Record that decisions already made reach the documents that do not follow them.

    The text is that of the decisions, oldest first, so it may correct a requirement; not when
    one of them was the agent's own (spec 49 section 2.2).
    """
    ids = sorted({g.decision for g in gaps if g.decision})
    decided = [get_decision_record(store, i) for i in ids]
    ours = any(d.trigger is DrTrigger.DESIGN_GAP for d in decided)
    japanese = get_config(store).document_language is DocLanguage.JA
    names = ", ".join(ids)
    dr = new_dr(
        store,
        DrTrigger.DESIGN_GAP if ours else DrTrigger.CLARIFICATION,
        f"確定済みの決定（{names}）を、未反映の文書に反映する。"
        if japanese
        else f"Carry out the decisions already made ({names}) in the documents that differ.",
        list(dict.fromkeys(i for g in gaps for i in g.items)),
    )
    approved, _ = approve_dr(
        store,
        dr.id,
        DECISION_AGENT,
        "\n".join(f"{d.id}: {d.decision}" for d in decided),
        rationale="\n".join(g.text for g in gaps),
    )
    sourced = approved.model_copy(update={"source": source})
    save_decision_record(store, sourced, "record the source of")
    return sourced


def propagator(
    store: ProjectStore, templates_root: Path, picker: ModelPicker
) -> Callable[[str], bool]:
    """Propagate an autonomous DR like a human's: the standard tier revises, the strong reviews."""

    from masterba.change.propagate import propagate_dr  # change.propagate imports pipeline

    tiers = (Tier.STANDARD, Tier.STRONG)

    def propagate(dr_id: str) -> bool:
        reviser = picker.factory(tier_model(tiers[0], picker.env))
        reviewer = picker.factory(tier_model(tiers[1], picker.env))
        run_id = source_run(store, get_decision_record(store, dr_id))
        if run_id is not None:  # spec 47 section 4: the run that needed the DR pays for it
            ledger = decision_ledger(store, run_id)
            reviser = ledger.wrap(reviser, "document-reviser", tier_model(tiers[0], picker.env))
            reviewer = ledger.wrap(reviewer, "qa-reviewer", tier_model(tiers[1], picker.env))
        try:
            propagate_dr(store, templates_root, dr_id, reviser, qa_llm=reviewer)
        except LifecycleError:
            return False
        return get_decision_record(store, dr_id).status is DrStatus.PROPAGATED

    return propagate


def _decidable(store: ProjectStore) -> set[str]:
    """What a Decision Record of the agent may name."""
    kinds = ("requirement", "item", "test_case")
    return {n for n, kind in known_nodes(store).items() if kind in kinds}


def _settle_readiness(
    store: ProjectStore,
    picker: ModelPicker,
    result: ImplResult,
    propagate: Callable[[str], bool],
    allowed: int,
    planned: bool,
) -> tuple[str | None, list[str]]:
    """Settle the gaps of the readiness review: why the run stays stopped, and the DRs made.

    (None, []) when the agent sees no gap in any of them (spec 47 section 4). Decisions made
    before are carried out by a DR of their own, except in a run that has a plan: that one
    applies one DR (spec 49 section 2.2).
    """
    if unfinished_dr(store, result.run_id) is None:  # else decided before, stopped half way
        if allowed <= 0:
            limit = get_config(store).autonomous_dr_limit
            return f"the limit of {limit} decision(s) of the decision agent was reached", []
        inputs = load_inputs(store)
        documents = documents_view(inputs, design_lines(inputs))
        against = [g for g in result.gaps if g.decision]
        if against:
            from masterba.change.conflicts import evidence  # change imports pipeline

            items = list(dict.fromkeys(i for g in against for i in g.items))
            stated = evidence(store, items, [g.text for g in against])
            documents += f"\n\n<statements>\n{stated}\n</statements>"
        try:
            settled, problem = settle(
                decision_ledger(store, result.run_id),
                picker,
                result.gaps,
                documents=documents,
                decisions=full_decisions(store),
                known=_decidable(store),
            )
        except LLMError as error:
            return f"the decision agent gave no usable answer: {error}", []
        if problem is not None:
            return problem, []
        source = f"{result.run_id}: " + "; ".join(result.escalations)[:500]
        own = settled.decision
        if planned and own and settled.carried:
            own = merged([own, *(_as_decision(store, g) for g in settled.carried)])
        elif settled.carried:
            _carry_dr(store, settled.carried, source)
        if own is not None:
            _gap_dr(store, own, source)
    made: list[str] = []
    while (dr_id := unfinished_dr(store, result.run_id)) is not None:
        made.append(dr_id)
        if not propagate(dr_id):
            return not_propagated(store, dr_id), made
    return None, made


def _as_decision(store: ProjectStore, gap: ReadinessGap) -> GapDecision:
    assert gap.decision is not None
    text = get_decision_record(store, gap.decision).decision or ""
    return GapDecision(
        gap=True,
        description=gap.line(),
        decision=f"{gap.decision}: {text}",
        rationale=gap.text,
        items=gap.items,
    )


def run_impl_autonomously(
    store: ProjectStore,
    picker: ModelPicker,
    sandbox: Sandbox,
    propagate: Callable[[str], bool],
    **options: Any,
) -> ImplResult:
    """`run_impl`, then settle each stop the team can settle and go on (spec 45 sections 2-4).

    A design gap becomes a DR (`propagate` revises the documents for it and returns whether it
    reached `propagated`), then the affected slices re-run. A slice that stalled with no gap in
    it is split once by the architect (section 4.1). The loop ends when the run is done, a stop
    is outside the team (section 4), a fail-closed check refuses, `autonomous_dr_limit` DRs were
    made, or the run stalls again after its re-plan.
    """
    cancel_stop(store)  # spec 55 section 5: a request from before this run stops no run
    result = run_impl(store, picker, sandbox, **options)
    options = {**options, "before_open": None}  # the models were asked once, before the first run
    limit = get_config(store).autonomous_dr_limit
    made: list[str] = []
    gap: str | None = None
    while result.status is TeamRunStatus.ESCALATED and settleable(result.escalations):
        if result.gaps:  # spec 47 section 4: all gaps of the design in one decision step
            planned = stopped_run(store) is not None
            with charged(store, result.run_id):
                gap, ids = _settle_readiness(
                    store, picker, result, propagate, limit - len(made), planned
                )
            made += ids
            if gap:
                break
            dr_id = ids[-1] if ids else None
            go_on = (
                {"resume": None, "from_dr": dr_id}
                if dr_id and planned
                else {"resume": Resume(result.run_id), "from_dr": None, "settled": True}
            )
            try:
                result = run_impl(store, picker, sandbox, **{**options, **go_on})
            except (InvalidDocumentError, NothingToRerunError) as error:
                gap = f"{dr_id} could not be applied to the code: {error}"
                break
            continue
        problem: str | None = None
        answer: GapDecision | None = None
        pending = unfinished_dr(store, result.run_id)
        if pending is not None:  # decided before, stopped half way: finish it
            pass
        elif len(made) >= limit:
            problem = f"the limit of {limit} decision(s) of the decision agent was reached"
        else:
            inputs = load_inputs(store)
            lines = design_lines(inputs)
            model, llm = picker.llm(Role.DECISION_AGENT)
            ledger = decision_ledger(store, result.run_id)
            try:
                with charged(store, result.run_id):
                    answer = decide_gap(
                        ledger.wrap(llm, Role.DECISION_AGENT.value, model),
                        escalations=[*result.escalations, *run_context(store, result.run_id)],
                        documents=documents_view(inputs, lines),
                        decisions=decision_texts(store),
                    ).value
            except LLMError as error:
                gap = f"the decision agent gave no usable answer: {error}"
                break
            problem = refusal(answer, _decidable(store))
        if problem is not None:
            stalled = stalled_slice(result.escalations)
            if answer is not None and not answer.gap and stalled and not result.replanned:
                # section 4.1: no gap in a stalled slice; split it once and go on
                reason = "; ".join(result.escalations)[:2000]
                result = run_impl(
                    store,
                    picker,
                    sandbox,
                    **{
                        **options,
                        "resume": Resume(result.run_id),
                        "from_dr": None,
                        "split": Split(stalled, reason),
                    },
                )
                continue
            gap = problem
            break
        if pending is None:
            assert answer is not None
            source = f"{result.run_id}: " + "; ".join(result.escalations)[:500]
            pending = _gap_dr(store, answer, source).id
        made.append(pending)
        with charged(store, result.run_id):
            finished = propagate(pending)
        if not finished:
            gap = not_propagated(store, pending)
            break
        try:
            result = run_impl(
                store, picker, sandbox, **{**options, "resume": None, "from_dr": pending}
            )
        except (InvalidDocumentError, NothingToRerunError) as error:
            gap = f"{pending} could not be applied to the code: {error}"
            break
    used = run_tokens(store, result.run_id)  # with the last decision, also when it did not help
    return replace(result, decisions=tuple(made), known_gap=gap, tokens_used=used)


def work_tree_prices(store: ProjectStore) -> PriceTable | None:
    """The price table of the work tree (spec 24 section 4); None when it has none or it is bad."""
    try:
        table = PriceStore(store.root.parent / ".masterba" / "prices.json").get()
    except (OSError, ValueError):
        return None
    return None if table.empty else table


def _result(
    team: Team,
    run: TeamRun,
    profile: StackProfile,
    architecture: Architecture | None,
    done: Sequence[str],
    stats: dict[str, SliceStats],
    tokens_by_model: dict[str, int],
) -> ImplResult:
    return ImplResult(
        status=run.status,
        run_id=run.run_id,
        profile=profile.id,
        slices=tuple(s.id for s in architecture.plan.slices) if architecture else (),
        done=tuple(done),
        escalations=tuple(run.escalations),
        tokens_used=run.tokens_used or 0,
        stats={k: v.as_dict() for k, v in stats.items()},
        tokens_by_model=dict(tokens_by_model),
        tokens=token_split(RunLedger(team.run_dir).calls()),
    )
