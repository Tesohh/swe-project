from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlmodel import SQLModel

import src.db


def test_migrations_match_models():
    SQLModel.metadata.drop_all(src.db.engine)
    with src.db.engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    src.db.migrate()

    with src.db.engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), SQLModel.metadata) == []
