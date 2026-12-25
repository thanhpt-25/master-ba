# @trace scaffold
"""How the application creates its tables (the migrations themselves need PostgreSQL)."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect

from app.main import create_app
from app.shared.infrastructure import schema
from app.shared.infrastructure.db import Base, make_engine


class _Engine:
    """Stands for a PostgreSQL engine: only what `prepare_schema` asks before it decides."""

    class dialect:
        name = "postgresql"

    def begin(self) -> Any:
        raise RuntimeError("migrations")


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    engines: list[object] = []
    monkeypatch.setattr(Base.metadata, "create_all", engines.append)
    monkeypatch.delenv("DB_SYNC", raising=False)
    return engines


def _folder(root: Path, *names: str) -> Path:
    (root / "versions").mkdir()
    for name in names:
        (root / "versions" / name).touch()
    return root


def test_scaffold_no_migration_takes_the_tables_from_the_models(
    tmp_path: Path, created: list[object]
) -> None:
    schema.prepare_schema(_Engine(), _folder(tmp_path, ".gitkeep"))  # type: ignore[arg-type]
    assert len(created) == 1


@pytest.mark.parametrize("setting", [None, "false"])
def test_scaffold_a_migration_is_applied(
    tmp_path: Path, created: list[object], monkeypatch: pytest.MonkeyPatch, setting: str | None
) -> None:
    if setting:
        monkeypatch.setenv("DB_SYNC", setting)
    with pytest.raises(RuntimeError, match="migrations"):
        schema.prepare_schema(_Engine(), _folder(tmp_path, "0001_schema.py"))  # type: ignore[arg-type]
    assert created == []


def test_scaffold_a_test_database_and_sqlite_never_use_migrations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _folder(tmp_path, "0001_schema.py")
    monkeypatch.delenv("DB_SYNC", raising=False)
    create_app("sqlite:///:memory:", "x" * 32)
    engine = make_engine("sqlite:///:memory:")
    schema.prepare_schema(engine, folder)
    assert "users" in inspect(engine).get_table_names()
