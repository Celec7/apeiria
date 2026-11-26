"""Run canonical schema migrations using the supplied SQLite connection."""

from alembic import context

from apeiria.db.models import Base

connection = context.config.attributes["connection"]
context.configure(connection=connection, target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
