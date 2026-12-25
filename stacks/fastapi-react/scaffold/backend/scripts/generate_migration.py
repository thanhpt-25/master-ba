# @trace scaffold
"""Writes the difference between the migrations and the models as one new file in
`migrations/versions/`, then proves it: an application started on an empty database from the
migrations alone has exactly the tables of its models.

Run from `backend/` as `python -m scripts.generate_migration`. Needs an EMPTY database in
DATABASE_URL (it is emptied again).
"""

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.operations import ops
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.main import create_app
from app.shared.infrastructure.db import Base, make_engine
from app.shared.infrastructure.schema import MIGRATIONS, migration_config, prepare_schema


def _drops(container: ops.OpContainer) -> Iterator[tuple[str, str | None]]:
    for op in container.ops:
        if isinstance(op, ops.DropTableOp):
            yield op.table_name, None
        elif isinstance(op, ops.DropColumnOp):
            yield op.table_name, op.column_name
        elif isinstance(op, ops.OpContainer):
            yield from _drops(op)


def _guard_sql(table: str, column: str | None) -> str:
    where = f' WHERE "{column}" IS NOT NULL' if column else ""
    name = f"{table}.{column}" if column else table
    return (
        "DO $guard$ BEGIN IF current_setting('app.allow_data_loss', true) IS DISTINCT FROM 'true' "
        f'AND EXISTS (SELECT 1 FROM "{table}"{where}) THEN RAISE EXCEPTION '
        f"'{name} にデータが残っています。保存してから "
        "PGOPTIONS=-c app.allow_data_loss=true で一度起動してください。'; END IF; END $guard$"
    )


def _write(engine: Engine) -> list[Path]:
    """One new file with what the models have and the migrations do not give."""
    before = set((MIGRATIONS / "versions").glob("*.py"))
    config = migration_config()
    data_loss: list[str] = []

    def guard(context: Any, revision: Any, directives: list[ops.MigrationScript]) -> None:
        script = directives[0]
        if script.upgrade_ops is None or script.upgrade_ops.is_empty():
            directives[:] = []
            return
        drops = list(_drops(script.upgrade_ops))
        data_loss.extend(f"{t}.{c}" if c else t for t, c in drops)
        script.upgrade_ops.ops[:0] = [ops.ExecuteSQLOp(_guard_sql(t, c)) for t, c in drops]

    config.attributes["guard"] = guard
    config.attributes["data_loss"] = data_loss
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.revision(
            config, message="schema", autogenerate=True, rev_id=f"{len(before) + 1:04d}"
        )
    return sorted(set((MIGRATIONS / "versions").glob("*.py")) - before)


def main() -> None:
    os.environ["DB_SYNC"] = "false"
    engine = make_engine(os.environ["DATABASE_URL"])
    with engine.begin() as connection:
        found = connection.execute(text("SELECT 1 FROM pg_tables WHERE schemaname = 'public'"))
        if found.first() is not None:
            sys.exit("DATABASE_URL must name an empty database: this command deletes its tables")
    app = create_app()  # loads every model
    prepare_schema(engine)
    written = _write(engine)
    try:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        with TestClient(app):  # the start-up of the application: migrations, then its seeds
            pass
        with engine.connect() as connection:
            options = {"compare_server_default": True}
            context = MigrationContext.configure(connection, opts=options)
            left = compare_metadata(context, Base.metadata)
        if left:
            raise RuntimeError(
                f"the migrations do not give the tables of the models; still needed: {left}"
            )
    except BaseException:
        for path in written:
            path.unlink()
        raise
    print(f"written: {written[0].name}" if written else "no change of the tables")


if __name__ == "__main__":
    main()
