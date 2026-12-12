# @trace scaffold
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.health.api import router as health_router
from app.identity.application.seed_admin import SeedAdminService
from app.identity.infrastructure.bcrypt_hasher import BcryptPasswordHasher
from app.identity.infrastructure.jwt_tokens import JwtTokenIssuer
from app.identity.infrastructure.sqlalchemy_user_repository import SqlAlchemyUserRepository
from app.identity.interface import api as identity_api
from app.identity.interface.auth import current_user
from app.shared.infrastructure.db import Base, make_engine, make_sessions, session_scope


def create_app(database_url: str | None = None, jwt_secret: str | None = None) -> FastAPI:
    url = database_url or os.environ["DATABASE_URL"]
    engine = make_engine(url)
    sessions = make_sessions(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The scaffold creates tables from the models; a real release adds migrations.
        if os.environ.get("DB_SYNC", "true") != "false":
            Base.metadata.create_all(engine)
        login_id, password = os.environ.get("ADMIN_LOGIN_ID"), os.environ.get("ADMIN_PASSWORD")
        if login_id and password:
            for session in session_scope(sessions):
                SeedAdminService(SqlAlchemyUserRepository(session), app.state.hasher).ensure(
                    login_id, password
                )
        yield
        engine.dispose()

    app = FastAPI(title="業務システム", lifespan=lifespan)
    app.state.sessions = sessions
    app.state.hasher = BcryptPasswordHasher()
    app.state.tokens = JwtTokenIssuer(jwt_secret or os.environ.get("JWT_SECRET", ""))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173")],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Public routes first; every other router depends on current_user.
    app.include_router(health_router)
    app.include_router(identity_api.public)
    app.include_router(identity_api.protected, dependencies=[Depends(current_user)])
    return app
