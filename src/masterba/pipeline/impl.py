"""Implementation stage: approved design + tests -> architect -> TDD slices -> code (spec 44).

Built so far: the architect and its gate, scaffold filling, the red/green loop of the unit
tests (44.3), code gates, review and the coder's questions (44.4), frontend files in the slices
and the system step with IT and ST (44.5). Reports follow.
"""

import datetime as dt
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from masterba.agents.depth import depth_view
from masterba.impl.agents import ArchitectDraft, propose_architecture
from masterba.impl.architecture import (
    Architecture,
    assign_architecture,
    check_architecture,
    domain_model_markdown,
)
from masterba.impl.changes import (
    ChangePlan,
    change_set,
    plan_change,
    read_baseline,
    read_slice_plan,
    write_baseline,
    write_slice_plan,
)
from masterba.impl.index import assign_code_units
from masterba.impl.report import build_report, record_results, write_report
from masterba.impl.sandbox import Limits, Sandbox
from masterba.impl.stack import STACKS_DIR, StackProfile, conventions, load_profile
from masterba.impl.tiers import ModelPicker, Role
from masterba.impl.workspace import (
    add_context_folders,
    code_dir,
    copy_scaffold,
    refresh_lint_configs,
    scan_workspace,
    workspace_dir,
)
from masterba.llm import LLMOutputError
from masterba.models import (
    BasicDesignContent,
    DetailDesignContent,
    DomainModel,
    Slice,
    SlicePlan,
    StackChoice,
    TeamRun,
    TestCaseItem,
    TestSpecContent,
)
from masterba.models.enums import CodeStage, DrStatus, ItemStatus, ReviewStage, TeamRunStatus
from masterba.pipeline.basic import DESIGN_DOC_ID, IT_DOC_ID, ST_DOC_ID
from masterba.pipeline.detail import DETAIL_DOC_ID, UT_DOC_ID
from masterba.pipeline.stage import Resume, document_exists
from masterba.rendering.project import render_to_project
from masterba.review.gates import ReviewError, phase_state
from masterba.team import RecordingLLM, ResumeError, Team
from masterba.team.impl_loop import (
    ChangeBrief,
    ImplContext,
    ImplProgress,
    SliceStats,
    progress_of,
    run_slices,
    stats_from,
)
from masterba.team.impl_system import run_system, system_stats_from
from masterba.team.models import MessageType, TaskStatus
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    get_code_index,
    get_config,
    get_decision_record,
    get_document,
    write_code_index,
)
from masterba.trace_store.git import commit_paths, restore_paths

ARCHITECT_ATTEMPTS = 3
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
    code_units: int = 0
    # The system step (IT and ST after the last slice); empty when it did not run.
    system: dict[str, Any] = field(default_factory=dict)
    report: str | None = None  # code/reports/RUN-####.json, relative to the project
    results_written: tuple[str, ...] = ()  # "DOC-TEST_UT-0001 v2"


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


def plan_dr(store: ProjectStore, dr_id: str) -> ChangePlan:
    """The slices a propagated DR affects (spec 44 section 10.1); refuses when it cannot run."""
    dr = get_decision_record(store, dr_id)
    if dr.status is not DrStatus.PROPAGATED:
        raise InvalidDocumentError(
            f"{dr_id} is {dr.status.value}; only a propagated DR can be applied"
        )
    baseline, plan = read_baseline(store), read_slice_plan(store)
    if baseline is None or plan is None or not get_code_index(store).units:
        raise InvalidDocumentError("this project has no finished code run; run `masterba run impl`")
    found = change_set(store, baseline.upstream, (*REQUIRED_DOCS, *OPTIONAL_DOCS))
    return plan_change(dr_id, plan, found)


def _checked_change(store: ProjectStore, dr_id: str) -> ChangePlan:
    change = plan_dr(store, dr_id)
    if change.uncovered:
        raise InvalidDocumentError(
            f"{dr_id} adds items no slice covers ({', '.join(change.uncovered)}); "
            "the architect does not re-plan yet"
        )
    if not change.affected:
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


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


def _architect(
    team: Team,
    picker: ModelPicker,
    inputs: Inputs,
    lines: dict[str, str],
    profile: StackProfile,
    stack_conventions: str,
    tokens_by_model: dict[str, int],
    tokens_by_role: dict[str, int],
) -> tuple[Architecture | None, list[str]]:
    view = documents_view(inputs, lines)
    detail_items = list(inputs.detail.items)
    task = team.add_task("domain model and slice plan", "architect")
    team.set_status(task, TaskStatus.IN_PROGRESS)
    feedback: list[str] = []
    for _ in range(ARCHITECT_ATTEMPTS):
        team.begin_round()
        if team.budget_exhausted():
            return None, [f"token budget exhausted ({team.tokens_used}/{team.token_budget})"]
        model, llm = picker.llm(Role.ARCHITECT)
        try:
            result = propose_architecture(
                RecordingLLM(llm, team),
                documents=view,
                conventions=stack_conventions,
                feedback=feedback,
            )
        except LLMOutputError as error:
            spent = error.input_tokens + error.output_tokens
            team.charge(spent)
            tokens_by_model[model] = tokens_by_model.get(model, 0) + spent
            tokens_by_role["architect"] = tokens_by_role.get("architect", 0) + spent
            feedback = ["your answer could not be read; call the tool with the full structure"]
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
            )
        if not errors and architecture is not None:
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
        team.post("gate", "architect", MessageType.FEEDBACK, None, "; ".join(errors)[:2000])
    return None, [
        f"the architect's plan failed its gate {ARCHITECT_ATTEMPTS} times: "
        + "; ".join(feedback[:5])
    ]


def _open(
    store: ProjectStore, upstream: dict[str, int], resume: Resume | None, trigger: str = "initial"
) -> tuple[Team, dict[str, dict[str, Any]]]:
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
        store, CodeStage.CODE, resume.run_id, 10_000, config.impl_token_budget
    )
    if checkpoint.upstream != upstream:
        raise ResumeError(
            f"the inputs of {resume.run_id} changed since it ran "
            f"(then {checkpoint.upstream}, now {upstream}); start a new run"
        )
    return team, {k: v for k, v in checkpoint.drafts.items() if v is not None}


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
) -> ImplResult:
    """Run the implementation team; commits per green slice and once at the end.

    `from_dr` applies a propagated Decision Record to existing code: only the affected slices
    run (spec 44 section 10.1). A resumed run that was started that way continues as one.

    A run that reaches `done` writes its report and the test results as new versions of the
    test specifications, rendered when `templates_root` is given.
    """
    if from_dr is None and resume is None:
        check_start(store)
    else:
        check_review(store)
    profile, choice = _stack(store, stacks_dir, stack)
    inputs = load_inputs(store)
    lines = design_lines(inputs)
    stack_conventions = conventions(stacks_dir, profile.id)
    config = get_config(store)
    change: ChangePlan | None = None
    if from_dr is not None and resume is None:
        change = _checked_change(store, from_dr)
    team, saved = _open(store, inputs.versions, resume, from_dr or "initial")
    if resume is not None and team.trigger.startswith("DR-"):
        from_dr = team.trigger
        change = _checked_change(store, from_dr)
    code = code_dir(store.path)
    workspace = workspace_dir(store.path)
    stack_path = code / "stack.json"

    def commit(paths: Sequence[Path], message: str) -> None:
        commit_paths(store.root, list(paths), f"code({store.project_id}): {message}")

    if resume is not None and workspace.exists():
        # spec 44 section 10.2: the half-written slice of the stopped run is not kept
        restore_paths(store.root, [workspace])
        if refresh_lint_configs(stacks_dir / profile.id, workspace):
            commit([workspace], f"refresh lint configuration {team.run_id}")

    tokens_by_model: dict[str, int] = {}
    saved_progress = ImplProgress.model_validate(saved.get("progress") or {})
    tokens_by_role: dict[str, int] = dict(saved_progress.tokens_by_role)
    if "domain_model" in saved and "slice_plan" in saved:
        architecture = Architecture(
            DomainModel.model_validate(saved["domain_model"]),
            SlicePlan.model_validate(saved["slice_plan"]),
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
            team, picker, inputs, lines, profile, stack_conventions, tokens_by_model, tokens_by_role
        )
        if found is None:
            team.escalate(reasons)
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
    if change is not None and not saved:
        done = [i.id for i in architecture.plan.slices if i.id not in change.affected]
    system = system_stats_from(saved_progress.system)
    system_done = saved_progress.system_done

    def save(progress: ImplProgress) -> None:
        drafts = {"domain_model": architecture.model, "slice_plan": architecture.plan}
        team.save_checkpoint({**drafts, "progress": progress}, {})

    def checkpoint(item: Slice, all_stats: dict[str, SliceStats]) -> None:
        commit([workspace], f"checkpoint {team.run_id} {item.id}")
        save(progress_of(done, all_stats, system.as_dict(), system_done, context))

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
        limits=limits or Limits(),
        stats=stats,
        tokens_by_model=tokens_by_model,
        language=config.document_language,
        frontend=choice.options.get("frontend", "react") != "none",
        results=dict(saved_progress.results),
        coverage=dict(saved_progress.coverage),
        tokens_by_role=tokens_by_role,
        change=ChangeBrief(change.changed_tests, change.notes) if change else None,
    )
    save(progress_of(done, stats, system.as_dict(), system_done, context))
    escalations = run_slices(context, done)
    if not escalations and not system_done:
        escalations = run_system(context, system)
        system_done = not escalations
        save(progress_of(done, stats, system.as_dict(), system_done, context))
        if system_done:
            commit([workspace], f"system tests {team.run_id}")
    if escalations:
        team.escalate(escalations)
        run = team.finish(TeamRunStatus.ESCALATED)
        result = _result(team, run, profile, architecture, done, stats, context.tokens_by_model)
        return ImplResult(**{**result.__dict__, "system": system.as_dict()})
    index = assign_code_units(get_code_index(store), scan_workspace(workspace, profile))
    index_path = write_code_index(store, index)
    run_at = dt.datetime.now(dt.UTC).replace(microsecond=0)
    report = build_report(
        store,
        run_id=team.run_id,
        profile=profile,
        choice=choice,
        architecture=architecture,
        cases=inputs.cases,
        index=index,
        results=context.results,
        coverage=context.coverage,
        stats={k: v.as_dict() for k, v in stats.items()},
        system=system.as_dict(),
        tokens_by_model=context.tokens_by_model,
        tokens_by_role=context.tokens_by_role,
        run_at=run_at,
    )
    report_file = write_report(store, report)
    baseline_file = write_baseline(store, team.run_id, inputs.versions)
    paths = [index_path, workspace, report_file, baseline_file]
    if change is not None:
        paths.append(write_slice_plan(store, architecture.plan))
        message = f"change {team.run_id} for {from_dr} ({len(change.affected)} slices re-run)"
    else:
        message = f"implement {team.run_id} ({profile.id}, {len(architecture.plan.slices)} slices)"
    commit(paths, message)
    test_docs = [d for d in TEST_DOCS if d in inputs.versions]
    recorded = record_results(store, test_docs, context.results, team.run_id, run_at)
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
        "slice_stats": result.stats,
        "code_units": result.code_units,
        "system": result.system,
        "report": result.report,
        "results_written": list(result.results_written),
    }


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
    )
