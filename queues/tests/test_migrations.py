"""The migrations against a real database. empty_engine keeps the schema changes away from the other tests."""

import logging
import os
import subprocess
import sys

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.util import CommandError
from sqlalchemy import Engine, inspect, text
from sqlmodel import SQLModel

import src.db
from tests.conftest import reset_schema

# all constraints and indexes by name, with the check and WHERE conditions
DEFINITIONS = """
    SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace = 'public'::regnamespace
    UNION
    SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'
"""


def tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def definitions(engine: Engine) -> dict[str, set[str]]:
    """Definitions by name. A unique constraint and its index share one name."""
    found: dict[str, set[str]] = {}
    with engine.connect() as conn:
        for name, definition in conn.execute(text(DEFINITIONS)):
            if not name.startswith("alembic_version"):
                found.setdefault(name, set()).add(definition)
    return found


def test_migrations_match_models(empty_engine):
    src.db.migrate()
    with empty_engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), SQLModel.metadata) == []


def test_constraints_and_indexes_match_models(empty_engine):
    """autogenerate does not find a change of a check constraint or of a partial index condition."""
    src.db.migrate()
    migrated = definitions(empty_engine)
    # the names that autogenerate does not compare
    assert {"ck_queue_state", "ck_queue_gate_rejected", "ck_vote_weight", "uq_room_playing"} <= migrated.keys()

    reset_schema(empty_engine)
    with empty_engine.begin() as conn:
        SQLModel.metadata.create_all(conn)
    assert migrated == definitions(empty_engine)


def test_second_migrate_changes_nothing(empty_engine):
    src.db.migrate()
    before = definitions(empty_engine)
    src.db.migrate()
    assert definitions(empty_engine) == before


def test_downgrade_to_base_and_upgrade_again(empty_engine):
    src.db.migrate()
    before = definitions(empty_engine)
    command.downgrade(src.db.alembic_config(), "base")
    assert tables(empty_engine) == set()
    src.db.migrate()
    assert definitions(empty_engine) == before


def test_processes_that_start_together(empty_engine):
    env = {**os.environ, "DATABASE_URL": empty_engine.url.render_as_string(hide_password=False)}
    code = "import src.db; src.db.migrate(attempts=1)"
    processes = [subprocess.Popen([sys.executable, "-c", code], env=env) for _ in range(3)]
    assert [process.wait(timeout=60) for process in processes] == [0, 0, 0]
    assert tables(empty_engine) == set(SQLModel.metadata.tables)


def test_old_database_is_refused(empty_engine, caplog):
    with empty_engine.begin() as conn:
        SQLModel.metadata.create_all(conn)
    with pytest.raises(CommandError):
        src.db.migrate()
    assert [record.levelname for record in caplog.records if record.name == "src.db"] == ["CRITICAL"]
    assert "README.md" in caplog.text
    assert not inspect(empty_engine).has_table("alembic_version")


def test_migrate_keeps_the_service_logs(empty_engine):
    log = logging.getLogger("src.main")
    root = logging.getLogger()
    before = (root.level, list(root.handlers))
    src.db.migrate()
    assert not log.disabled
    assert (root.level, root.handlers) == before


# --- 0002, new states ---


def test_downgrade_of_0002_keeps_the_open_entries(empty_engine):
    command.upgrade(src.db.alembic_config(), "0002")
    with empty_engine.begin() as conn:
        conn.execute(text("INSERT INTO rooms (name, user_id) VALUES ('r', 1)"))
        for song, state in enumerate(["downloading", "rejected", "requested"], 1):
            conn.execute(text("INSERT INTO queue_items (room_id, song_id, state) VALUES (1, :song, :state)"), {"song": song, "state": state})
    command.downgrade(src.db.alembic_config(), "0001")
    with empty_engine.connect() as conn:
        rows = conn.execute(text("SELECT song_id, state FROM queue_items ORDER BY song_id")).all()
    assert [tuple(row) for row in rows] == [(1, "requested"), (3, "requested")]


# --- 0003, accept of rejected songs ---


def test_upgrade_to_0003_does_not_let_the_host_accept_old_rejections(empty_engine):
    command.upgrade(src.db.alembic_config(), "0002")
    with empty_engine.begin() as conn:
        conn.execute(text("INSERT INTO rooms (name, user_id) VALUES ('r', 1)"))
        conn.execute(text("INSERT INTO queue_items (room_id, song_id, state, reject_reason) VALUES (1, 1, 'rejected', 'x'), (1, 2, 'downloading', NULL)"))
    src.db.migrate()
    with empty_engine.connect() as conn:
        rows = conn.execute(text("SELECT state, reject_reason, gate_rejected, by_host FROM queue_items ORDER BY song_id")).all()
    assert [tuple(row) for row in rows] == [("rejected", "x", False, False), ("downloading", None, False, False)]
