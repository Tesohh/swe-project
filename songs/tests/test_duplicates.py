"""One song row per video: url forms, the lookup route, and parallel requests on real threads."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import yt_dlp
from fastapi.testclient import TestClient
from sqlmodel import select

import src.download
import src.main
from src.models import Song
from tests.conftest import video_id, video_url
from tests.helpers import request_song

ABC = video_url("abc")
ID = video_id("abc")
FORMS = [ABC, f"https://youtu.be/{ID}?si=x", f"https://music.youtube.com/watch?list=PL1&v={ID}", f"https://m.youtube.com/shorts/{ID}"]


def request(url: str = ABC):
    """A request with its own client, so that threads can call it."""
    return request_song(TestClient(src.main.app, raise_server_exceptions=False), url)


def lookup(client, url: str):
    return client.get("/internal/songs/lookup", params={"query": url})


# --- url forms ---


def test_all_url_forms_use_one_row(session, ydl):
    songs = [request(url).json()["song"] for url in reversed(FORMS)]
    assert {song["id"] for song in songs} == {1}
    # source_url is the standard form, found_by is the input of the first guest
    assert (songs[0]["source_url"], songs[0]["found_by"]) == (ABC, FORMS[-1])
    assert ydl.extract_calls == ydl.download_calls == [ABC]
    assert len(session.exec(select(Song)).all()) == 1


def test_id_of_ytdlp_wins(session, ydl):
    other = video_url("other")
    ydl.infos[other] = ydl.infos[ABC]
    song = request(other).json()["song"]
    assert (song["source_id"], song["source_url"]) == (ID, ABC)
    assert request(ABC).json()["song"]["id"] == song["id"]
    # the row exists now, so the other url needs only the metadata
    assert request(other).json()["song"]["id"] == song["id"]
    assert ydl.download_calls == [ABC]


def test_url_with_no_id_uses_the_id_of_ytdlp(ydl):
    # yt-dlp reads only the first 11 characters
    long = f"{ABC}xx"
    ydl.infos[long] = ydl.infos[ABC]
    assert request(long).json()["song"]["source_url"] == ABC
    assert request(ABC).json()["song"]["id"] == 1


def test_metadata_with_no_video_id_is_400(session, ydl):
    ydl.infos[ABC]["id"] = None
    assert request().status_code == 400
    assert session.exec(select(Song)).all() == []


# --- lookup ---


def test_lookup_finds_all_url_forms(client, ydl):
    song_id = request().json()["song"]["id"]
    ydl.extract_calls.clear()
    ydl.download_calls.clear()
    assert [lookup(client, url).json() for url in FORMS] == [{"song_id": song_id}] * 4
    assert ydl.extract_calls == ydl.download_calls == []


@pytest.mark.parametrize("url", [ABC, "https://www.youtube.com/playlist?list=PL1"])
def test_lookup_of_an_unknown_song_is_null(client, ydl, url):
    response = lookup(client, url)
    assert (response.status_code, response.json()) == (200, {"song_id": None})
    assert ydl.extract_calls == []


@pytest.mark.parametrize("query", ["", " ", "https://a.example/x", "a.example/x"])
def test_lookup_of_a_refused_url_is_422(client, query):
    assert lookup(client, query).status_code == 422


@pytest.mark.parametrize("query", ["despacito", "AC/DC Back in Black", "ytsearch50:x"])
def test_lookup_of_search_terms_is_null(client, ydl, query):
    response = lookup(client, query)
    assert (response.status_code, response.json()) == (200, {"song_id": None})
    assert ydl.extract_calls == []


# --- parallel requests ---


@pytest.fixture
def slow_download(ydl, monkeypatch):
    """Downloads wait for .go. .fail holds the numbers of the downloads that fail, from 1."""

    control = SimpleNamespace(started=threading.Event(), go=threading.Event(), fail=set())
    original = ydl.download

    def download(self, urls):
        control.started.set()
        assert control.go.wait(timeout=20)
        original(self, urls)
        if len(ydl.download_calls) in control.fail:
            raise yt_dlp.utils.DownloadError("network error")

    monkeypatch.setattr(ydl, "download", download)
    return control


def run_parallel(control, count: int = 6) -> list:
    """Responses of count requests for one video, which run while the first download waits."""
    with ThreadPoolExecutor(count) as pool:
        first = pool.submit(request)
        assert control.started.wait(timeout=20)
        rest = [pool.submit(request, FORMS[n % len(FORMS)]) for n in range(1, count)]
        time.sleep(0.5)  # the other requests reach the lock
        assert not any(future.done() for future in [first, *rest])
        control.go.set()
        return [future.result(timeout=30) for future in [first, *rest]]


def test_parallel_requests_make_one_download(session, ydl, slow_download):
    responses = run_parallel(slow_download)
    assert [response.status_code for response in responses] == [200] * 6
    assert {response.json()["song"]["id"] for response in responses} == {1}
    assert ydl.download_calls == [ABC]
    assert len(session.exec(select(Song)).all()) == 1


def test_parallel_inserts_make_one_row(session, ydl, monkeypatch):
    # all requests read the metadata before one of them saves the row
    barrier = threading.Barrier(6)
    original = ydl.extract_info

    def extract_info(self, url, download=False):
        barrier.wait(timeout=20)
        return original(self, url, download)

    monkeypatch.setattr(ydl, "extract_info", extract_info)
    with ThreadPoolExecutor(6) as pool:
        responses = list(pool.map(request, [ABC] * 6))
    assert [response.status_code for response in responses] == [200] * 6
    assert len({response.json()["song"]["id"] for response in responses}) == 1
    assert ydl.download_calls == [ABC]
    assert len(session.exec(select(Song)).all()) == 1


def test_waiting_request_downloads_when_the_first_download_fails(session, ydl, slow_download):
    slow_download.fail = {1}
    responses = run_parallel(slow_download)
    assert [response.status_code for response in responses] == [502, 200, 200, 200, 200, 200]
    songs = session.exec(select(Song)).all()
    assert {response.json()["song"]["id"] for response in responses[1:]} == {song.id for song in songs}
    assert len(songs) == 1
    assert ydl.download_calls == [ABC, ABC]
    assert [path.stem for path in src.download.SONGS_DIR.iterdir()] == [str(songs[0].id)]


def test_all_downloads_fail(session, slow_download):
    slow_download.fail = set(range(1, 100))
    responses = run_parallel(slow_download)
    assert [response.status_code for response in responses] == [502] * 6
    # queue entries can refer to the row
    assert len(session.exec(select(Song)).all()) == 1
    assert list(src.download.SONGS_DIR.iterdir()) == []


def test_more_waiting_requests_than_database_connections(session, slow_download):
    # the pool has 15 connections. A request that waits must not keep one, or the other requests get none
    slow_download.fail = {1}
    codes = [response.status_code for response in run_parallel(slow_download, 25)]
    assert codes == [502] + [200] * 24
    assert len(session.exec(select(Song)).all()) == 1
