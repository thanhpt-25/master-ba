# @trace scaffold
"""How the application creates its tables: from its migrations once it has any."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

from app.shared.infrastructure.db import Base

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"


def migration_config(folder: Path = MIGRATIONS) -> Config:
    config = Config()
    config.set_main_option("script_location", str(folder).replace("%", "%%"))
    config.set_main_option("path_separator", "os")
    return config


def prepare_schema(engine: Engine, folder: Path = MIGRATIONS) -> None:
    """Apply the pending migrations. Without any, with DB_SYNC=true (a throw-away test database)
    or on SQLite (unit tests), the tables come from the models."""
    setting = os.environ.get("DB_SYNC")
    has_files = any((folder / "versions").glob("*.py"))
    if (
        engine.dialect.name == "sqlite"
        or setting == "true"
        or (setting != "false" and not has_files)
    ):
        Base.metadata.create_all(engine)
        return
    config = migration_config(folder)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
