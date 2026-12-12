# @trace scaffold:identity
"""Needs DATABASE_URL (a throw-away PostgreSQL) and JWT_SECRET, set by the sandbox."""

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    os.environ.setdefault("ADMIN_LOGIN_ID", "it-admin")
    os.environ.setdefault("ADMIN_PASSWORD", "it password 1")
    with TestClient(create_app()) as test_client:
        yield test_client


def test_scaffold_login_through_the_api(client: TestClient) -> None:
    login = client.post(
        "/auth/login",
        json={"loginId": os.environ["ADMIN_LOGIN_ID"], "password": os.environ["ADMIN_PASSWORD"]},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['accessToken']}"}
    assert client.get("/auth/me", headers=headers).status_code == 200


def test_scaffold_wrong_password_and_missing_token(client: TestClient) -> None:
    wrong = client.post("/auth/login", json={"loginId": "it-admin", "password": "wrong"})
    assert wrong.status_code == 401
    assert client.get("/auth/me").status_code == 401
