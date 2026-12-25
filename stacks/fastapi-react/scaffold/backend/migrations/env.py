# @trace scaffold
"""Alembic's entry point; `app.shared.infrastructure.schema` gives it the open connection."""

from alembic import context

from app.shared.infrastructure.db import Base

context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=Base.metadata,
    compare_server_default=True,
    process_revision_directives=context.config.attributes.get("guard"),
)
with context.begin_transaction():
    context.run_migrations()
