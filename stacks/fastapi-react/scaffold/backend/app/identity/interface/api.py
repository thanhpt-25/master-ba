# @trace scaffold:identity
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.identity.application.login import LoginService
from app.identity.infrastructure.sqlalchemy_user_repository import SqlAlchemyUserRepository
from app.identity.interface.auth import CurrentUser
from app.shared.domain.errors import DomainError
from app.shared.infrastructure.db import session_scope


class LoginBody(BaseModel):
    loginId: str
    password: str


class LoginResponse(BaseModel):
    accessToken: str
    roles: list[str]


class MeResponse(BaseModel):
    sub: str
    loginId: str
    roles: list[str]


def db_session(request: Request) -> Iterator[Session]:
    yield from session_scope(request.app.state.sessions)


def login_service(
    request: Request, session: Annotated[Session, Depends(db_session)]
) -> LoginService:
    return LoginService(
        SqlAlchemyUserRepository(session), request.app.state.hasher, request.app.state.tokens
    )


public = APIRouter(prefix="/auth", tags=["auth"])
protected = APIRouter(prefix="/auth", tags=["auth"])


@public.post("/login")
def login(
    body: LoginBody, service: Annotated[LoginService, Depends(login_service)]
) -> LoginResponse:
    try:
        result = service.login(body.loginId, body.password)
    except DomainError as error:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=error.code) from None
    return LoginResponse(accessToken=result.access_token, roles=list(result.roles))


@protected.get("/me")
def me(user: CurrentUser) -> MeResponse:
    return MeResponse(sub=user.sub, loginId=user.login_id, roles=list(user.roles))
