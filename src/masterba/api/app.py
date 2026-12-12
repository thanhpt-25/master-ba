"""The FastAPI application: routes, security middleware, error mapping, static web app."""

import logging
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from masterba.accounts import (
    AccessError,
    AuditLog,
    LimitStore,
    PriceStore,
    ProjectAccess,
    UsageLedger,
)
from masterba.agents import QaOutputInvalidError
from masterba.api import (
    routes_accounts,
    routes_admin,
    routes_auth,
    routes_code,
    routes_docs,
    routes_drs,
    routes_knowledge,
    routes_library,
    routes_projects,
    routes_questions,
    routes_reviews,
    routes_stages,
    routes_templates,
    routes_trace,
)
from masterba.api.auth import AuthError, LoginThrottle, SessionSigner, UserStore
from masterba.api.deps import COOKIE, AppState
from masterba.api.jobs import Job, JobManager
from masterba.api.settings import Settings
from masterba.calibration import CalibrationError
from masterba.change import LifecycleError, PatchError
from masterba.guard import prune_transcripts, transcript_days
from masterba.knowledge import (
    KbCommitError,
    KbError,
    KnowledgeUnavailableError,
    SearchArgumentError,
    UnknownSourceError,
)
from masterba.knowledge.embedder import RagUnavailableError
from masterba.library import TemplateAccess, TemplateAccessError, UnknownSetError, sync_builtin
from masterba.llm import LLMError
from masterba.rendering import RenderError
from masterba.review import ReviewError
from masterba.trace_store import NotFoundError, TraceStoreError
from masterba.trace_store.git import acting_as

logger = logging.getLogger(__name__)
FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def create_app(settings: Settings, frontend_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="MasterBA", docs_url=None, redoc_url=None, openapi_url=None)
    users = UserStore(settings.state_dir / "users.json", settings.hash_iterations)
    audit = AuditLog(settings.state_dir / "audit.sqlite3")

    def job_started(job: Job) -> None:
        audit.record(
            job.user or "unknown",
            "job.start",
            target=job.id,
            project=job.project_id,
            detail={"kind": job.kind},
        )

    app.state.masterba = AppState(
        settings=settings,
        users=users,
        signer=SessionSigner(settings.state_dir / "secret"),
        throttle=LoginThrottle(),
        jobs=JobManager(settings.state_dir / "jobs", on_submit=job_started),
        access=ProjectAccess(settings.state_dir / "access.json", settings.projects, users.list),
        usage=UsageLedger(
            settings.state_dir / "usage.sqlite3", LimitStore(settings.state_dir / "limits.json")
        ),
        audit=audit,
        prices=PriceStore(settings.state_dir / "prices.json"),
        templates=TemplateAccess(
            settings.state_dir / "template_access.json", settings.templates, users.list
        ),
    )

    # Hand existing projects to the first admin before anyone new signs in (spec 23 section 3).
    app.state.masterba.access.migrate()
    # Template sets get an owner too, and the built-in set is the one this app ships (spec 29).
    app.state.masterba.templates.migrate()
    # Spec 30: shared sets that show personal data or a secret become private, and old
    # transcripts are removed.
    for set_id in app.state.masterba.templates.downgrade_unsafe():
        audit.record("system", "template.private_by_guard", target=set_id, source="startup")
        logger.warning("template set %s made private: it holds personal data or a secret", set_id)
    pruned = prune_transcripts(settings.root, transcript_days())
    if pruned:
        logger.info("removed %d transcript file(s) past the retention period", pruned)
    updated = sync_builtin(settings.root)
    if updated:
        logger.info("updated %d built-in template file(s) from the app bundle", len(updated))

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if (
            request.url.path.startswith("/api")
            and request.method in UNSAFE_METHODS
            and request.headers.get("X-MasterBA") != "1"
        ):
            response: Response = JSONResponse(
                {"detail": "missing X-MasterBA header"}, status_code=403
            )
        else:
            # Spec 23 section 10: commits made for this request name the signed-in user. A
            # cookie that is not valid gives no name; the route then refuses the request.
            token = request.cookies.get(COOKIE)
            session = app.state.masterba.signer.session(token) if token else None
            with acting_as(session.name if session else None):
                response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(NotFoundError)
    async def not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(UnknownSetError)
    async def unknown_set(_: Request, exc: UnknownSetError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(UnknownSourceError)
    async def unknown_source(_: Request, exc: UnknownSourceError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ReviewError)
    async def review_refused(_: Request, exc: ReviewError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KnowledgeUnavailableError)
    async def kb_unavailable(_: Request, exc: KnowledgeUnavailableError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KbCommitError)
    async def kb_commit(_: Request, exc: KbCommitError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=500)

    @app.exception_handler(AccessError)
    @app.exception_handler(TemplateAccessError)
    @app.exception_handler(AuthError)
    @app.exception_handler(KbError)
    @app.exception_handler(SearchArgumentError)
    @app.exception_handler(RagUnavailableError)
    @app.exception_handler(TraceStoreError)
    @app.exception_handler(LifecycleError)
    @app.exception_handler(CalibrationError)
    @app.exception_handler(PatchError)
    @app.exception_handler(RenderError)
    @app.exception_handler(QaOutputInvalidError)
    @app.exception_handler(LLMError)
    async def rejected(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error")
        return JSONResponse({"detail": "internal error"}, status_code=500)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        """Unauthenticated liveness check (spec 11 section 5.4); reads no project data."""
        return {"status": "ok", "version": version("masterba")}

    for module in (
        routes_accounts,
        routes_admin,
        routes_auth,
        routes_projects,
        routes_code,
        routes_stages,
        routes_docs,
        routes_trace,
        routes_drs,
        routes_questions,
        routes_reviews,
        routes_knowledge,
        routes_templates,
        routes_library,
    ):
        app.include_router(module.router)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def unknown_api(rest: str) -> JSONResponse:
        return JSONResponse({"detail": "no such endpoint"}, status_code=404)

    directory = frontend_dir or FRONTEND
    app.mount("/", StaticFiles(directory=directory, html=True, check_dir=False), name="web")
    return app
