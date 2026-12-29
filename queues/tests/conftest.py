"""Test setup: a throwaway postgres database, a client, and a login helper.

The tests never use DATABASE_URL from the environment, so they cannot touch a real database.
Set TEST_DATABASE_URL to point them at another server.
"""

import os

from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
DB_NAME = "queues_test"
SCHEMA_DB_NAME = "queues_schema_test"  # for tests that change the schema

os.environ["DATABASE_URL"] = make_url(TEST_DATABASE_URL).set(database=DB_NAME).render_as_string(hide_password=False)
os.environ["JWT_SECRET_KEY"] = "test-secret"
# only the tests of the decision model set these
os.environ.pop("DECISION_BASE", None)
os.environ.pop("DECISION_API_KEY", None)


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


def new_client() -> TestClient:
    # https, because the auth cookie is secure. A server error becomes a 500 response, as a real client sees it
    return TestClient(src.main.app, base_url="https://testserver", raise_server_exceptions=False)


@pytest.fixture
def client(services):
    """Client of a started app. The download tasks need the lifespan and one event loop for all requests."""
    with new_client() as client:
        yield client


@pytest.fixture
def login(client):
    """login(user_id) sets the token cookie of user_id on client."""

    def _login(user_id: int) -> TestClient:
        client.cookies.set(TOKEN_COOKIE, token_for(user_id))
        return client

    return _login


# --- fakes of the songs and auth services ---

SONGS = "http://songs:8000"

HOST = 1
GUEST = 2
OTHER = 3


def song_url(song_id: int) -> str:
    return f"https://youtube.example/watch?v={song_id}"


def fake_song(song_id: int) -> dict:
    """Same keys as song_payload in the songs service."""
    return {
        "id": song_id,
        "title": f"song {song_id}",
        "artist": "artist",
        "uploader": "uploader",
        "duration": 180,
        "source_id": str(song_id),
        "source_url": song_url(song_id),
        "found_by": song_url(song_id),
        "tagger_result": None,
        "filename": f"{song_id}.mp3",
    }


def tagged_song(song_id: int, quality: str) -> dict:
    result = {"p_music": 0.9, "quality": quality, "genres": {}, "moods": {}, "energy": 0.5, "windows": 6}
    return fake_song(song_id) | {"tagger_result": result}


@pytest.fixture
def services():
    """Mocks songs. A request for song_url(n) gives song n. The lookup knows a song after its metadata call. The songs have no tagger result."""
    import json

    import httpx
    import respx

    known: set[int] = set()

    def song_id_of(query: str) -> int:
        return int(query.rsplit("=", 1)[1])

    def metadata(request: httpx.Request) -> httpx.Response:
        song_id = song_id_of(json.loads(request.content)["query"])
        known.add(song_id)
        return httpx.Response(200, json={"song": fake_song(song_id)})

    def download(request: httpx.Request, song_id: str) -> httpx.Response:
        return httpx.Response(200, json={"song": fake_song(int(song_id))})

    def lookup(request: httpx.Request) -> httpx.Response:
        song_id = song_id_of(request.url.params["query"])
        return httpx.Response(200, json={"song_id": song_id if song_id in known else None})

    def by_ids(request: httpx.Request) -> httpx.Response:
        ids = [int(i) for i in request.url.params.get_list("ids")]
        return httpx.Response(200, json={"songs": [fake_song(i) for i in ids]})

    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SONGS}/internal/songs/metadata", name="metadata").mock(side_effect=metadata)
        router.post(url__regex=rf"^{SONGS}/internal/songs/(?P<song_id>\d+)/download$", name="download").mock(side_effect=download)
        router.get(f"{SONGS}/internal/songs/lookup", name="lookup").mock(side_effect=lookup)
        router.get(f"{SONGS}/internal/songs", name="by_ids").mock(side_effect=by_ids)
        yield router


@pytest.fixture
def published(monkeypatch):
    """List of (room_id, event) that the routes publish."""
    from src.events import events

    sent: list[tuple[int, dict]] = []
    original = events.publish

    def record(room_id: int, event: dict) -> None:
        sent.append((room_id, event))
        original(room_id, event)

    monkeypatch.setattr(events, "publish", record)
    return sent
