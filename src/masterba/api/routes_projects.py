"""Projects: list, create, settings and the overview (spec 08 section 2)."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request

from masterba.api.auth import User
from masterba.api.deps import (
    AppState,
    audit,
    state_of,
)
from masterba.api.roles import Admin, AdminUser, Me, Signed, Store, Viewer
from masterba.api.routes_docs import run_summaries
from masterba.api.schemas import (
    STAGES,
    CreateProjectBody,
    GuardSettingsBody,
    ProjectBudgetBody,
    PropagationModeBody,
)
from masterba.guard import clean_terms
from masterba.models import ProjectConfig
from masterba.models.enums import DrStatus, QuestionStatus, ReviewStage
from masterba.review import STAGE_DOCS, blocking_phase, phase_state
from masterba.trace_store import (
    DuplicateIdError,
    ProjectStore,
    create_project,
    document_versions,
    get_config,
    get_document,
    get_trace_links,
    list_decision_records,
    list_questions,
    list_requirements,
    set_config,
)
from masterba.trace_store.git import ensure_ready

router = APIRouter(prefix="/api")

STAGE_TYPE = {"brd": "BRD", "srs": "SRS", "basic": "BASIC_DESIGN", "detail": "DETAIL_DESIGN"}


def _project_json(app: AppState, store: ProjectStore, user: User) -> dict[str, Any]:
    entry = app.access.entry(store.project_id) or {}
    return {
        **get_config(store).model_dump(mode="json"),
        "owner": entry.get("owner"),
        "my_role": app.access.role_of(store.project_id, user),
    }


@router.get("/projects")
def list_projects(request: Request, user: Me) -> list[dict[str, Any]]:
    """Only the projects the user owns, was given, or every project for an admin."""
    app = state_of(request)
    return [
        _project_json(app, ProjectStore(app.settings.projects, pid), user)
        for pid in app.access.visible(user)
    ]


@router.post("/projects", status_code=201)
def new_project(request: Request, body: CreateProjectBody, user: Signed) -> dict[str, Any]:
    """An approver or admin creates a project and becomes its owner (spec 23 section 2)."""
    app = state_of(request)
    settings = app.settings
    ensure_ready(settings.root)
    if not app.templates.sees(body.company_id, user):
        raise HTTPException(status_code=400, detail=f"no template set {body.company_id}")
    config = ProjectConfig(**body.model_dump())
    try:
        store = create_project(settings.projects, config)
    except DuplicateIdError as exc:
        # Do not tell whose project it is; it may not be visible to this user.
        raise HTTPException(
            status_code=400, detail=f"{body.project_id} is taken; choose another project id"
        ) from exc
    app.access.create(store.project_id, user.name)
    audit(request, user.name, "project.create", project=store.project_id, target=store.project_id)
    return _project_json(app, store, user)


@router.post("/projects/{pid}/settings/token-budget", dependencies=[Admin])
def update_token_budget(store: Store, body: ProjectBudgetBody) -> dict[str, Any]:
    current = get_config(store)
    updated = current.model_copy(update={"team_token_budget": body.team_token_budget})
    set_config(store, ProjectConfig.model_validate(updated.model_dump()))
    return get_config(store).model_dump(mode="json")


@router.post("/projects/{pid}/settings/propagation-mode", dependencies=[Admin])
def update_propagation_mode(store: Store, body: PropagationModeBody) -> dict[str, Any]:
    updated = get_config(store).model_copy(update={"propagation_mode": body.propagation_mode})
    set_config(store, ProjectConfig.model_validate(updated.model_dump()))
    return get_config(store).model_dump(mode="json")


@router.post("/projects/{pid}/settings/guard")
def update_guard(
    request: Request, store: Store, body: GuardSettingsBody, user: AdminUser
) -> dict[str, Any]:
    """Masking settings (spec 30 section 2.3); only a global admin may switch masking off."""
    current = get_config(store)
    if current.pii_masking and not body.pii_masking and user.role != "admin":
        raise HTTPException(status_code=403, detail="only an administrator may switch masking off")
    terms = clean_terms(body.masking_terms)
    updated = current.model_copy(update={"pii_masking": body.pii_masking, "masking_terms": terms})
    set_config(store, ProjectConfig.model_validate(updated.model_dump()))
    audit(
        request,
        user.name,
        "project.guard",
        project=store.project_id,
        target=store.project_id,
        pii_masking=body.pii_masking,
        terms=len(terms),
    )
    return get_config(store).model_dump(mode="json")


def stage_status(store: ProjectStore, stage: str, running: bool) -> dict[str, Any]:
    docs = []
    for doc_id in STAGE_DOCS[ReviewStage(stage)]:
        versions = document_versions(store, doc_id)
        if versions:
            doc, _ = get_document(store, doc_id)
            docs.append({"id": doc_id, "version": versions[-1], "status": doc.status.value})
    runs = [
        r
        for r in run_summaries(store, running)
        if r["stage"] == STAGE_TYPE[stage] and r["trigger"] == "initial"
    ]
    last = runs[0] if runs else None
    if running:
        status = "running"
    elif last is not None and last["status"] in {"escalated", "waiting_for_input"}:
        status = last["status"]
    elif len(docs) == len(STAGE_DOCS[ReviewStage(stage)]):
        status = "done"
    else:
        status = "not_started"
    review = phase_state(store, ReviewStage(stage))
    blocked = blocking_phase(store, ReviewStage(stage))
    types = {doc_id.split("-")[1] for doc_id in STAGE_DOCS[ReviewStage(stage)]}
    asked = sum(
        1
        for q in list_questions(store)
        if q.status is QuestionStatus.OPEN and q.stage.value in types
    )
    return {
        "stage": stage,
        "status": status,
        "documents": docs,
        "last_run": last,
        "review": review,
        "waiting_for": blocked.value if blocked else None,
        "open_questions": asked,
    }


@router.get("/projects/{pid}")
def overview(request: Request, store: Store, user: Annotated[User, Viewer]) -> dict[str, Any]:
    app = state_of(request)
    job = app.jobs.running(store.project_id)
    stages = [
        stage_status(store, stage, job is not None and job.kind == f"stage:{stage}")
        for stage in STAGES
    ]
    questions = [
        f"{q.id}: {q.text}" for q in list_questions(store) if q.status is QuestionStatus.OPEN
    ]
    return {
        "project": _project_json(app, store, user),
        "stages": stages,
        "counts": {
            "requirements": len(list_requirements(store)),
            "links": len(get_trace_links(store)),
            "open_drs": sum(
                1 for d in list_decision_records(store) if d.status is not DrStatus.CLOSED
            ),
            "open_questions": len(questions),
        },
        "job": job.to_json() if job else None,
        "open_questions": questions,
        "pending_drs": [
            {"id": d.id, "description": d.description}
            for d in list_decision_records(store)
            if d.status is DrStatus.APPROVED and d.affected_documents
        ],
    }
