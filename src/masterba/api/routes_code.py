"""The Implementation phase in the dashboard: stack, runs, code, reports (spec 44 s. 8.1)."""

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from masterba.api import code_view
from masterba.api.auth import User
from masterba.api.deps import AppState, metered, require_model, require_quota, state_of
from masterba.api.jobs import JobBusyError
from masterba.api.roles import Approver, Signed, Store, Viewer
from masterba.api.schemas import RunImplBody, StackBody
from masterba.impl.docker_sandbox import (
    DockerEngine,
    DockerSandbox,
    SandboxUnavailableError,
    ensure_image,
)
from masterba.impl.preflight import check_models
from masterba.impl.report import autonomous_decisions, get_report
from masterba.impl.sandbox import Sandbox
from masterba.impl.stack import (
    STACKS_DIR,
    StackProfile,
    StackProfileError,
    list_profiles,
    load_profile,
)
from masterba.impl.tiers import ModelPicker
from masterba.impl.workspace import code_dir
from masterba.models import StackChoice
from masterba.models.enums import DrStatus
from masterba.pipeline import Resume, impl_summary, start_problem
from masterba.pipeline.impl import (
    check_review,
    check_start,
    plan_dr,
    propagator,
    run_impl_autonomously,
)
from masterba.rendering.code_report import code_report_bytes, code_report_filename
from masterba.review import ReviewError
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    get_code_index,
    list_decision_records,
)
from masterba.trace_store.git import commit_paths

router = APIRouter(prefix="/api")

_RUN = re.compile(r"^RUN-\d{4}$")
_SLICE = re.compile(r"^SL-\d{2,4}$")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _saved_choice(store: ProjectStore) -> StackChoice | None:
    path = code_dir(store.path) / "stack.json"
    if not path.is_file():
        return None
    return StackChoice.model_validate_json(path.read_text(encoding="utf-8"))


def _profile_json(profile: StackProfile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "title": profile.title,
        "description": profile.description,
        "languages": list(profile.languages),
        "options": {
            key: {"label": option.label, "values": list(option.values)}
            for key, option in profile.options.items()
        },
    }


def _docker_problem(app: AppState) -> str | None:
    """Why the sandbox cannot be used now; a Docker ping, never an image build."""
    if app.settings.sandbox_factory is not None:
        return None
    try:
        DockerEngine().ping()
    except SandboxUnavailableError as exc:
        return str(exc)
    return None


def _start_state(app: AppState, store: ProjectStore) -> dict[str, Any]:
    reason = start_problem(store) or _docker_problem(app)
    return {"can_start": reason is None, "reason": reason}


def _choice(profile_id: str, options: dict[str, str]) -> StackChoice:
    """The resolved choice; an unknown profile or option is a 400."""
    try:
        profile = load_profile(STACKS_DIR, profile_id)
        return profile.resolve(StackChoice(profile=profile_id, options=options))
    except (StackProfileError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _has_code(store: ProjectStore) -> bool:
    return bool(get_code_index(store).units)


@router.get("/projects/{pid}/code/stack", dependencies=[Viewer])
def read_stack(request: Request, store: Store) -> dict[str, Any]:
    app = state_of(request)
    saved = _saved_choice(store)
    return {
        "profiles": [_profile_json(p) for p in list_profiles(STACKS_DIR)],
        "choice": saved.model_dump(mode="json") if saved else None,
        "locked": _has_code(store),
        **_start_state(app, store),
    }


@router.put("/projects/{pid}/code/stack", dependencies=[Approver])
def save_stack(store: Store, body: StackBody) -> dict[str, Any]:
    if _has_code(store):
        raise HTTPException(
            status_code=409, detail="the project already has code; the stack is fixed"
        )
    choice = _choice(body.profile, body.options)
    path = code_dir(store.path) / "stack.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(choice.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    options = ", ".join(f"{k}={v}" for k, v in choice.options.items())
    commit_paths(
        store.root,
        [path],
        f"code({store.project_id}): choose stack {choice.profile}"
        + (f" ({options})" if options else ""),
    )
    return choice.model_dump(mode="json")


def _sandbox_for(app: AppState) -> Callable[[StackProfile], Sandbox]:
    """The server's sandbox; the real one builds the stack image on first use, inside the job."""
    if app.settings.sandbox_factory is not None:
        return app.settings.sandbox_factory

    def real(profile: StackProfile) -> Sandbox:
        engine = DockerEngine()
        engine.ping()
        tag = ensure_image(engine, STACKS_DIR / profile.id)
        return DockerSandbox(profile, tag, engine)

    return real


def _impl_work(
    app: AppState,
    user: User,
    store: ProjectStore,
    choice: StackChoice | None,
    resume: str | None,
    from_dr: str | None = None,
) -> Callable[[], dict[str, Any]]:
    factory = metered(app, user, store.project_id, "stage:impl")
    sandbox_for = _sandbox_for(app)
    settings = app.settings

    def work() -> dict[str, Any]:
        chosen = choice or _saved_choice(store)
        if chosen is None:
            raise InvalidDocumentError("no stack chosen")
        profile = load_profile(STACKS_DIR, chosen.profile)
        picker = ModelPicker(factory)
        result = run_impl_autonomously(
            store,
            picker,
            sandbox_for(profile),
            propagator(store, settings.templates, picker),
            stack=choice,
            stacks_dir=STACKS_DIR,
            resume=Resume(resume) if resume else None,
            templates_root=settings.templates,
            from_dr=from_dr,
            before_open=lambda: check_models(picker),
        )
        return impl_summary(result)

    return work


@router.post("/projects/{pid}/stages/impl/run", status_code=202)
def run_impl_stage(
    request: Request, store: Store, body: RunImplBody, user: Signed
) -> dict[str, Any]:
    app = state_of(request)
    choice = _choice(body.stack.profile, body.stack.options) if body.stack else None
    if choice is None and _saved_choice(store) is None:
        raise HTTPException(status_code=400, detail="choose a stack first")
    if body.resume:
        selected = next((r for r in code_view.runs(store) if r["run_id"] == body.resume), None)
        if selected is None or not selected["resumable"]:
            raise HTTPException(status_code=409, detail="run is not resumable")
    busy = app.jobs.running(store.project_id)
    if busy is not None:
        raise HTTPException(
            status_code=409, detail=f"a job is already running for {busy.project_id}"
        )
    if body.from_dr and not body.resume:
        try:
            change = plan_dr(store, body.from_dr)
            check_review(store)
        except (InvalidDocumentError, ReviewError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if change.uncovered:
            items = ", ".join(change.uncovered)
            raise HTTPException(status_code=400, detail=f"adds items no slice covers: {items}")
        if not change.affected:
            raise HTTPException(status_code=400, detail="nothing to re-run")
    elif not body.resume:
        try:  # refused at once rather than as a failed job
            check_start(store)
        except (InvalidDocumentError, ReviewError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        problem = start_problem(store)
        if problem is not None:
            raise HTTPException(status_code=400, detail=problem)
    require_quota(app, user)
    require_model(app)
    problem = _docker_problem(app)
    if problem is not None:
        raise HTTPException(status_code=503, detail=problem)
    work = _impl_work(app, user, store, choice, body.resume, body.from_dr)
    try:
        job = app.jobs.submit(store.project_id, "stage:impl", work, user.name)
    except JobBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return job.to_json()


@router.get("/projects/{pid}/code/changes", dependencies=[Viewer])
def code_changes(store: Store) -> list[dict[str, Any]]:
    """Propagated DRs that change what the code is built from, with the slices they affect."""
    out: list[dict[str, Any]] = []
    for dr in list_decision_records(store):
        if dr.status is not DrStatus.PROPAGATED:
            continue
        try:
            change = plan_dr(store, dr.id)
        except InvalidDocumentError:
            return []  # no finished code run yet
        if change.affected or change.uncovered:
            out.append({**change.to_json(), "description": dr.description})
    return out


@router.get("/projects/{pid}/code/decisions", dependencies=[Viewer])
def code_decisions(store: Store) -> list[dict[str, Any]]:
    """Every DR the decision agent made (spec 45 section 2.2), newest first."""
    return [d.model_dump(mode="json") for d in autonomous_decisions(store)]


@router.get("/projects/{pid}/code/runs", dependencies=[Viewer])
def code_runs(store: Store) -> list[dict[str, Any]]:
    return code_view.runs(store)


@router.get("/projects/{pid}/code/tree", dependencies=[Viewer])
def code_tree(store: Store) -> list[dict[str, Any]]:
    return code_view.tree(store)


@router.get("/projects/{pid}/code/file", dependencies=[Viewer])
def code_file(store: Store, path: str) -> dict[str, Any]:
    found = code_view.read_file(store, path)
    if found is None:
        raise HTTPException(status_code=404, detail="no such file")
    return found


@router.get("/projects/{pid}/code/slice-diff", dependencies=[Viewer])
def code_slice_diff(store: Store, run: str, slice: str) -> dict[str, Any]:  # noqa: A002
    if not _RUN.match(run) or not _SLICE.match(slice):
        raise HTTPException(status_code=404, detail="no such slice")
    found = code_view.slice_diff(store, run, slice)
    if found is None:
        raise HTTPException(status_code=404, detail="no checkpoint for this slice")
    return found


@router.get("/projects/{pid}/code/domain-model", dependencies=[Viewer])
def code_domain_model(store: Store) -> dict[str, Any]:
    found = code_view.domain_model(store)
    if found is None:
        raise HTTPException(status_code=404, detail="no domain model yet")
    return found


def _report_or_404(store: ProjectStore, run: str | None) -> str | None:
    if run is not None and not _RUN.match(run):
        raise HTTPException(status_code=404, detail="no such run")
    return run


@router.get("/projects/{pid}/code/report", dependencies=[Viewer])
def code_report(store: Store, run: str | None = None) -> JSONResponse:
    try:
        report = get_report(store, _report_or_404(store, run))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(report.model_dump(mode="json"))


@router.get("/projects/{pid}/code/report.xlsx", dependencies=[Viewer])
def code_report_xlsx(store: Store, run: str | None = None) -> Response:
    chosen = _report_or_404(store, run)
    try:
        data = code_report_bytes(store, chosen)
        name = code_report_filename(store, chosen)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    plain = f"{store.project_id}_code-report_{chosen or 'latest'}.xlsx"
    disposition = f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition})


@router.get("/projects/{pid}/code/zip", dependencies=[Viewer])
def code_zip(store: Store) -> Response:
    if not _has_code(store):
        raise HTTPException(status_code=404, detail="no code yet")
    data = code_view.zip_bytes(store)
    if data is None:
        raise HTTPException(status_code=413, detail="the code is larger than 100 MB")
    name = f"{store.project_id}_code.zip"
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
