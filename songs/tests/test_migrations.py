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

    reset_schema(empty_engine)
    with empty_engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION vector"))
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
        conn.execute(text("CREATE EXTENSION vector"))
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


# --- 0003, source of the old rows ---


def songs_before_0003(engine: Engine, *rows: tuple[str | None, str | None]) -> None:
    """Database at 0002, with songs of these source_url and source_id."""
    command.upgrade(src.db.alembic_config(), "0002")
    with engine.begin() as conn:
        for url, source_id in rows:
            conn.execute(
                text("INSERT INTO songs (title, found_by, source_url, source_id) VALUES ('t', 'typed', :url, :source_id)"), {"url": url, "source_id": source_id}
            )


def song_rows(engine: Engine, columns: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(f"SELECT {columns} FROM songs ORDER BY id"))]


def test_source_of_old_songs(empty_engine):
    songs_before_0003(
        empty_engine, ("https://youtu.be/abcdefghijk?si=x", "abcdefghijk"), ("http://media/tone-1.mp3", "tone-1"), ("http://b/tone-1.mp3", "tone-1"), (None, None)
    )
    src.db.migrate()
    assert song_rows(empty_engine, "source, source_id, source_url, found_by") == [
        ("youtube", "abcdefghijk", "https://www.youtube.com/watch?v=abcdefghijk", "typed"),
        ("url", "http://media/tone-1.mp3", "http://media/tone-1.mp3", "typed"),
        ("url", "http://b/tone-1.mp3", "http://b/tone-1.mp3", "typed"),
        (None, None, None, "typed"),
    ]


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([("https://youtu.be/abcdefghijk", "abcdefghijk"), ("https://www.youtube.com/watch?v=abcdefghijk", "abcdefghijk")], r"same video: \[\[1, 2\]\]"),
        ([("https://youtu.be/abcdefghijk", None)], r"no video id: \[1\]"),
    ],
)
def test_old_songs_with_no_clear_source_stop_the_migration(empty_engine, rows, message):
    songs_before_0003(empty_engine, *rows)
    with pytest.raises(CommandError, match=message):
        src.db.migrate()
    # nothing is lost or half changed
    assert song_rows(empty_engine, "source_url, source_id") == rows
    assert song_rows(empty_engine, "(SELECT version_num FROM alembic_version)")[0] == ("0002",)
