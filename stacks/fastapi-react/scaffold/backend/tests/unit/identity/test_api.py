# @trace scaffold:identity
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.identity.application.seed_admin import SeedAdminService
from app.identity.infrastructure.sqlalchemy_user_repository import SqlAlchemyUserRepository
from app.main import create_app
from app.shared.infrastructure.db import session_scope


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # SQLite in memory keeps the unit level free of I/O; IT uses PostgreSQL.
    monkeypatch.setenv("ADMIN_LOGIN_ID", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "correct horse")
    app = create_app("sqlite+pysqlite:///:memory:", "s" * 32)
    with TestClient(app) as test_client:
        yield test_client


def test_scaffold_login_then_me(client: TestClient) -> None:
    login = client.post("/auth/login", json={"loginId": "admin", "password": "correct horse"})
    assert login.status_code == 200
    token = login.json()["accessToken"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["loginId"] == "admin" and me.json()["roles"] == ["admin"]


def test_scaffold_protected_by_default(client: TestClient) -> None:
    assert client.post("/auth/login", json={"loginId": "admin", "password": "x"}).status_code == 401
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/health").json() == {"status": "ok"}


def test_scaffold_repository_round_trip(client: TestClient) -> None:
    sessions = client.app.state.sessions  # type: ignore[attr-defined]
    for session in session_scope(sessions):
        repo = SqlAlchemyUserRepository(session)
        user = SeedAdminService(repo, client.app.state.hasher).ensure("bob", "pw")  # type: ignore[attr-defined]
        assert repo.find_by_id(user.id) == user
        assert repo.find_by_id("missing") is None
