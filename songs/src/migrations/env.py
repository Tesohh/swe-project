"""Alembic environment, used by migrate() at service start and by the alembic command."""

from alembic import context
from alembic.util import CommandError
from sqlalchemy import Connection, inspect, text
from sqlmodel import SQLModel

import src.db
import src.models

# any fixed number: all migration runs on one database use the same lock
LOCK_KEY = 19


def check_history(connection: Connection) -> None:
    """Refuses a database that has tables but no migration history. create_all made it, before the migrations existed."""
    tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
    if tables and not context.get_context().get_current_heads():
        raise CommandError('The database has tables but no migration history. See "Reset an old database" in README.md')


def run_migrations() -> None:
    """Runs all migrations in one transaction. A second process waits for the lock, then finds nothing to do."""
    with src.db.engine.connect() as connection:
        context.configure(connection=connection, target_metadata=SQLModel.metadata)
        with context.begin_transaction():
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
            check_history(connection)
            context.run_migrations()


if context.is_offline_mode():
    raise CommandError("The --sql option is not supported")
run_migrations()
