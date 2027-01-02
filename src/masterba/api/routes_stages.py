"""Intake upload, stage runs and jobs (spec 08 section 3)."""

import json
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from masterba.api.auth import User
from masterba.api.deps import (
    AppState,
    metered,
    require_model,
    require_quota,
    state_of,
)
from masterba.api.jobs import JobBusyError
from masterba.api.roles import Approver, Me, Signed, Store, Viewer
from masterba.api.routes_docs import run_summaries
from masterba.api.routes_projects import STAGE_TYPE
from masterba.api.schemas import (
    INTAKE_NAME,
    STAGES,
    RunStageBody,
)
from masterba.api.settings import MAX_UPLOAD_CHARS
from masterba.guard import Injection, UploadScan, find_injections, hidden_text, scan_text, summary
from masterba.intake import CONVERTED_SUFFIXES, intake_name, intake_text
from masterba.knowledge.safety import MAX_FILE_BYTES, check_upload
from masterba.models.enums import ReviewStage
from masterba.pipeline import (
    Resume,
    run_basic_design,
    run_brd,
    run_detail_design,
    run_srs,
    stage_summary,
)
from masterba.review import ReviewError, check_stage_start
from masterba.trace_store import (
    DuplicateIdError,
    InvalidDocumentError,
    NotFoundError,
    ProjectStore,
)

router = APIRouter(prefix="/api")


def _converted(folder: Path, name: str, data: bytes) -> str:
    """The Markdown text of an uploaded Word, PDF or Excel intake; the original is not kept."""
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        original = Path(scratch) / f"upload{Path(name).suffix.lower()}"
        original.write_bytes(data)
        try:
            return intake_text(original)
        except InvalidDocumentError as exc:
            detail = str(exc).replace(original.name, name)
            raise HTTPException(status_code=400, detail=detail) from exc


def _scanned(text: str) -> UploadScan:
    """Spec 30 section 3.2: a secret refuses the intake; personal data is reported."""
    scan = scan_text(text)
    refusal = scan.refusal()
    if refusal is not None:
        raise HTTPException(status_code=400, detail=refusal)
    return scan


def hidden_note(folder: Path, stored: str) -> Path:
    """Where the hidden parts of a converted intake are kept for its run (spec 65 section 3.1)."""
    return folder / f"{stored}.hidden.json"


def _held(folder: Path, stored: str, text: str, hidden: list[Injection]) -> list[dict[str, Any]]:
    """Write or clear the note of hidden parts; the findings for the response."""
    note = hidden_note(folder, stored)
    if hidden:
        note.write_text(json.dumps([h.to_json() for h in hidden], ensure_ascii=False), "utf-8")
    else:
        note.unlink(missing_ok=True)
    return [f.to_json() for f in [*find_injections(text), *hidden]]


def intake_held(folder: Path, stored: str, text: str) -> list[Injection]:
    """The findings a run of the stored intake waits on: its text and its kept hidden parts."""
    note = hidden_note(folder, stored)
    hidden = [Injection(**h) for h in json.loads(note.read_text("utf-8"))] if note.is_file() else []
    return [*find_injections(text), *hidden]


@router.post("/projects/{pid}/intake", status_code=201, dependencies=[Approver])
async def upload_intake(request: Request, store: Store, file: UploadFile) -> dict[str, Any]:
    """Store an intake for the BRD run; Word, PDF and Excel are converted at once (spec 19)."""
    name = file.filename or ""
    folder = state_of(request).settings.uploads_dir / store.project_id
    if Path(name).suffix.lower() in CONVERTED_SUFFIXES:
        data = await file.read(MAX_FILE_BYTES + 1)
        refusals = check_upload(name, data)
        if refusals:
            raise HTTPException(status_code=400, detail=refusals[0].message)
        stored = intake_name(name)
        text = _converted(folder, name, data)
        if len(text) > MAX_UPLOAD_CHARS:
            raise HTTPException(
                status_code=400, detail=f"longer than {MAX_UPLOAD_CHARS} characters"
            )
        scan = _scanned(text)
        (folder / stored).write_text(text, encoding="utf-8")
        held = _held(folder, stored, text, hidden_text(name, data))
        return {
            "name": stored,
            "converted_from": name,
            "findings": scan.report(),
            "injections": held,
        }
    if not INTAKE_NAME.match(name):
        raise HTTPException(
            status_code=400,
            detail="upload a .txt, .md, .docx, .pdf or .xlsx file; a text file needs a plain name",
        )
    raw = await file.read(MAX_UPLOAD_CHARS * 4 + 1)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="the file must be UTF-8 text") from exc
    if len(text) > MAX_UPLOAD_CHARS:
        raise HTTPException(status_code=400, detail=f"longer than {MAX_UPLOAD_CHARS} characters")
    scan = _scanned(text)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return {"name": name, "findings": scan.report(), "injections": _held(folder, name, text, [])}


def _stage_work(
    app: AppState, user: User, store: ProjectStore, stage: str, body: RunStageBody
) -> Any:
    settings = app.settings
    llm_factory = metered(app, user, store.project_id, f"stage:{stage}")
    intake_path = settings.uploads_dir / store.project_id / (body.intake or "")
    if stage == "brd" and (
        not body.intake or not INTAKE_NAME.match(body.intake) or not intake_path.exists()
    ):
        raise HTTPException(status_code=400, detail="upload an intake first and name it")
    if stage == "brd" and not body.resume and not body.accept_injection:  # spec 65 section 3.1
        held = intake_held(intake_path.parent, intake_path.name, intake_path.read_text("utf-8"))
        if held:
            raise HTTPException(
                status_code=409,
                detail=f"the intake holds text that reads like instructions to a model: "
                f"{summary(held)}. Read it, then confirm the run",
            )

    def work() -> dict[str, Any]:
        writer = llm_factory(settings.model)
        qa = llm_factory(settings.qa_model) if settings.qa_model else None
        tester = llm_factory(settings.test_model) if settings.test_model else None
        resume = (
            Resume(body.resume, body.rounds if body.rounds is not None else 1)
            if body.resume
            else None
        )
        if stage == "brd":
            result = run_brd(
                store,
                settings.templates,
                writer,
                intake_path,
                qa_llm=qa,
                reuse_intake=body.reuse_intake,
                resume=resume,
                accept_injection=True,  # checked above with the hidden parts of the upload
            )
        elif stage == "srs":
            result = run_srs(store, settings.templates, writer, qa_llm=qa, resume=resume)
        else:
            run = run_basic_design if stage == "basic" else run_detail_design
            result = run(
                store, settings.templates, writer, tester_llm=tester, qa_llm=qa, resume=resume
            )
        return stage_summary(result)

    return work


@router.post("/projects/{pid}/stages/{stage}/run", status_code=202)
def run_stage(
    request: Request, store: Store, stage: str, body: RunStageBody, user: Signed
) -> dict[str, Any]:
    if stage not in STAGES:
        raise HTTPException(status_code=404, detail="no such stage")
    app = state_of(request)
    runs = [
        r
        for r in run_summaries(store)
        if r["stage"] == STAGE_TYPE[stage] and r["trigger"] == "initial"
    ]
    if body.resume:
        selected = next((r for r in runs if r["run_id"] == body.resume), None)
        if selected is None or selected["status"] not in {"escalated", "waiting_for_input"}:
            raise HTTPException(status_code=409, detail="run is not resumable")
        if selected["waiting_questions"]:
            ids = ", ".join(q["id"] for q in selected["waiting_questions"])
            raise HTTPException(
                status_code=409, detail=f"answer or withdraw blocker questions first: {ids}"
            )
    else:
        waiting = next(
            (r for r in runs if r["status"] == "waiting_for_input" and r["waiting_questions"]), None
        )
        if waiting:
            ids = ", ".join(q["id"] for q in waiting["waiting_questions"])
            raise HTTPException(
                status_code=409,
                detail=f"resume {waiting['run_id']} after answering blocker questions: {ids}",
            )
    busy = app.jobs.running(store.project_id)
    if busy is not None:  # the running job may change what the checks below see
        raise HTTPException(
            status_code=409, detail=f"a job is already running for {busy.project_id}"
        )
    try:  # refused at once rather than as a failed job (spec 08 section 3)
        check_stage_start(store, ReviewStage(stage))
    except (DuplicateIdError, NotFoundError, ReviewError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    require_quota(app, user)
    require_model(app)
    work = _stage_work(app, user, store, stage, body)
    try:
        job = app.jobs.submit(store.project_id, f"stage:{stage}", work, user.name)
    except JobBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return job.to_json()


@router.get("/projects/{pid}/jobs", dependencies=[Viewer])
def project_jobs(request: Request, store: Store) -> list[dict[str, Any]]:
    return [j.to_json() for j in state_of(request).jobs.for_project(store.project_id)]


@router.get("/jobs/{job_id}")
def read_job(request: Request, job_id: str, user: Me) -> JSONResponse:
    app = state_of(request)
    job = app.jobs.get(job_id)
    if job is None or app.access.role_of(job.project_id, user) is None:
        raise HTTPException(status_code=404, detail="no such job")
    return JSONResponse(job.to_json())
