"""Test setup: a throwaway postgres database, a client, and a login helper.

The tests never use DATABASE_URL from the environment, so they cannot touch a real database.
Set TEST_DATABASE_URL to point them at another server.
"""

import os

from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
DB_NAME = "songs_test"
SCHEMA_DB_NAME = "songs_schema_test"  # for tests that change the schema

os.environ["DATABASE_URL"] = make_url(TEST_DATABASE_URL).set(database=DB_NAME).render_as_string(hide_password=False)
os.environ["JWT_SECRET_KEY"] = "test-secret"
os.environ.pop("SONG_EXTRA_HOSTS", None)
os.environ.pop("YTDLP_COOKIES_FILE", None)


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


# --- fakes of yt-dlp and the tagger ---

from typing import ClassVar

TAGGER = "http://inference:8000/analyze"


def video_id(name: str) -> str:
    """Id with 11 characters, as YouTube has."""
    return name.ljust(11, "_")


def video_url(name: str) -> str:
    """Standard url of the video."""
    return f"https://www.youtube.com/watch?v={video_id(name)}"


class FakeYDL:
    """Stand-in for yt_dlp.YoutubeDL. infos maps url -> info dict; fail_download holds urls whose download fails.
    ext is the extension of the file a download writes. search_error, when set, is raised by a search.
    """

    infos: ClassVar[dict[str, dict]] = {}
    fail_download: ClassVar[set[str]] = set()
    write_nothing: ClassVar[set[str]] = set()
    extract_calls: ClassVar[list[str]] = []
    download_calls: ClassVar[list[str]] = []
    opts_used: ClassVar[list[dict]] = []
    search_result: ClassVar[dict | None] = None
    search_error: ClassVar[Exception | None] = None
    ext: ClassVar[str] = "mp3"

    def __init__(self, opts: dict):
        self.opts = opts
        FakeYDL.opts_used.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url: str, download: bool = False):
        import yt_dlp

        FakeYDL.extract_calls.append(url)
        if url.startswith("ytsearch"):
            if FakeYDL.search_error is not None:
                raise FakeYDL.search_error
            return FakeYDL.search_result
        if url not in FakeYDL.infos:
            raise yt_dlp.utils.DownloadError(f"unsupported url {url}")
        return FakeYDL.infos[url]

    def download(self, urls: list[str]):
        from pathlib import Path

        import yt_dlp

        url = urls[0]
        FakeYDL.download_calls.append(url)
        template = self.opts["outtmpl"]
        if url in FakeYDL.fail_download:
            Path(template.replace("%(ext)s", "mp3.part")).write_bytes(b"partial")
            raise yt_dlp.utils.DownloadError("network error")
        if url in FakeYDL.write_nothing:
            return
        Path(template.replace("%(ext)s", FakeYDL.ext)).write_bytes(b"ID3 fake mp3 " * 100)


@pytest.fixture(autouse=True)
def ydl(monkeypatch, tmp_path):
    """Fake yt-dlp, and songs saved under tmp_path. Each test starts with one known video, "abc"."""
    import yt_dlp

    import src.download

    monkeypatch.setattr(src.download, "SONGS_DIR", tmp_path / "songs")
    FakeYDL.infos = {video_url("abc"): {"id": video_id("abc"), "title": "Song ABC", "uploader": "Chan", "duration": 200}}
    FakeYDL.fail_download = set()
    FakeYDL.write_nothing = set()
    FakeYDL.extract_calls = []
    FakeYDL.download_calls = []
    FakeYDL.opts_used = []
    FakeYDL.search_result = None
    FakeYDL.search_error = None
    FakeYDL.ext = "mp3"
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    # the fake file is not real audio
    monkeypatch.setattr(src.download, "_probe_duration", lambda path: 200.0)
    return FakeYDL


TAG_RESULT = {
    "p_music": 0.9,
    "genre": {"rock": 0.8, "metal": 0.5, "pop": 0.25},
    "mood": {"happy": 0.75, "energetic": 0.5, "calm": 0.125},
    "energy": 0.5,
    "windows": 6,
    "embedding": [1.0] + [0.0] * 767,
}


@pytest.fixture(autouse=True)
def tagger():
    """Fake tagger. It answers TAG_RESULT unless a test changes the route."""
    import respx

    import src.tagger

    src.tagger._failed_at.clear()
    with respx.mock(assert_all_called=False) as router:
        router.post(TAGGER, name="analyze").respond(200, json=TAG_RESULT)
        yield router
