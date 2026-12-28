"""Test setup: a throwaway postgres database, a client, and a login helper.

The tests never use DATABASE_URL from the environment, so they cannot touch a real database.
Set TEST_DATABASE_URL to point them at another server.
"""

import os

from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
DB_NAME = "auth_test"
SCHEMA_DB_NAME = "auth_schema_test"  # for tests that change the schema

os.environ["DATABASE_URL"] = make_url(TEST_DATABASE_URL).set(database=DB_NAME).render_as_string(hide_password=False)
os.environ["JWT_SECRET_KEY"] = "test-secret"


def _create_database(name: str) -> None:
    import psycopg2

    server = make_url(TEST_DATABASE_URL)
    conn = psycopg2.connect(
        host=server.host,
        port=server.port or 5432,
        user=server.username,
        password=server.password,
        dbname=server.database or "postgres",
    )
    conn.autocommit = True
    with conn.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        if cursor.fetchone() is None:
            cursor.execute(f'CREATE DATABASE "{name}"')
    conn.close()


_create_database(DB_NAME)

import pytest
from common.auth import TOKEN_COOKIE, create_access_token
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlmodel import Session, SQLModel, create_engine

import src.db
import src.main


def reset_schema(engine: Engine) -> None:
    """Removes all tables, the migration history and the extensions."""
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


@pytest.fixture(scope="session")
def migrated() -> None:
    """Runs the migrations one time, on an empty database."""
    reset_schema(src.db.engine)
    src.db.migrate()


@pytest.fixture(autouse=True)
def tables(migrated):
    """Empty tables for every test. The ids start at 1 again."""
    names = ", ".join(f'"{name}"' for name in SQLModel.metadata.tables)
    with src.db.engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def empty_engine(monkeypatch):
    """Points src.db at a second, empty database, so a test can change the schema."""
    _create_database(SCHEMA_DB_NAME)
    engine = create_engine(src.db.engine.url.set(database=SCHEMA_DB_NAME))
    reset_schema(engine)
    monkeypatch.setattr(src.db, "engine", engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session():
    with Session(src.db.engine) as session:
        yield session


def token_for(user_id: int) -> str:
    return create_access_token({"sub": str(user_id)})


@pytest.fixture
def client() -> TestClient:
    # https, because the auth cookie is secure. No "with", so the lifespan does not run.
    # A server error becomes a 500 response, as a real client sees it
    return TestClient(src.main.app, base_url="https://testserver", raise_server_exceptions=False)


@pytest.fixture
def login(client):
    """login(user_id) sets the token cookie of user_id on client."""

    def _login(user_id: int) -> TestClient:
        client.cookies.set(TOKEN_COOKIE, token_for(user_id))
        return client

    return _login
