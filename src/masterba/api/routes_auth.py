"""Sign in, sign out and who is signed in (spec 08 section 2, spec 23 section 8)."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from masterba.api.deps import (
    COOKIE,
    audit,
    state_of,
)
from masterba.api.roles import Me
from masterba.api.schemas import (
    LoginBody,
)

router = APIRouter(prefix="/api")


@router.post("/login")
def login(request: Request, body: LoginBody, response: Response) -> dict[str, str]:
    app = state_of(request)
    if app.throttle.locked(body.name):
        audit(request, "anonymous", "auth.login_failed", target=body.name, reason="locked")
        raise HTTPException(status_code=401, detail="sign-in failed")
    user = app.users.verify(body.name, body.password)
    if user is None:
        app.throttle.failure(body.name)
        audit(request, "anonymous", "auth.login_failed", target=body.name)
        raise HTTPException(status_code=401, detail="sign-in failed")
    app.throttle.success(body.name)
    app.users.touch_login(user.name)
    audit(request, user.name, "auth.login", target=user.name)
    response.set_cookie(
        COOKIE,
        app.signer.issue(user.name, app.settings.session_hours),
        max_age=app.settings.session_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    return {"name": user.name, "role": user.role}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    token = request.cookies.get(COOKIE)
    session = state_of(request).signer.session(token) if token else None
    if session is not None:
        audit(request, session.name, "auth.logout", target=session.name)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, user: Me) -> dict[str, Any]:
    """Who is signed in and how much of each usage window is left (spec 23 section 8)."""
    usage = state_of(request).usage.status(user.name)
    return {"name": user.name, "role": user.role, "usage": [w.to_json() for w in usage]}
