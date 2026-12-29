"""A song request with search terms."""

import socket

import pytest
import yt_dlp
from common.schemas import MAX_QUERY_LENGTH
from sqlmodel import select
from yt_dlp.extractor.youtube import YoutubeSearchIE
from yt_dlp.networking.exceptions import TransportError

import src.db
import src.download
from src.download import NO_RESULT, REQUEST_SEARCH_OPTS, SEARCH_OPTS
from src.models import Song
from src.ytdlp import BOT_CHECK
from tests.conftest import video_id, video_url
from tests.helpers import request_song

RealYDL = yt_dlp.YoutubeDL
ABC = video_url("abc")
SEARCH = "ytsearch10:despacito"
BOT_ERROR = yt_dlp.utils.DownloadError("ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot. Use --cookies")
NETWORK_ERROR = yt_dlp.utils.DownloadError("ERROR: timed out", (None, yt_dlp.utils.ExtractorError("x", cause=TransportError("timed out")), None))
RATE_LIMIT = yt_dlp.utils.DownloadError("ERROR: [youtube] abc: The current session has been rate-limited by YouTube")


def result(name: str, **fields) -> dict:
    """One entry of a flat search."""
    return {"_type": "url", "id": video_id(name), "url": video_url(name), "title": name, "duration": 200, "live_status": None} | fields


def info(name: str, **fields) -> dict:
    return {"id": video_id(name), "title": name, "uploader": "Chan", "duration": 200} | fields


def metadata(client, query: str = "despacito"):
    return client.post("/internal/songs/metadata", json={"query": query})


@pytest.fixture
def results(ydl):
    """results(*entries) sets the answer of the search."""

    def _results(*entries):
        ydl.search_result = {"_type": "playlist", "entries": list(entries)}

    return _results


@pytest.fixture
def video_errors(ydl, monkeypatch):
    """Errors of the metadata read, by url."""
    errors = {}
    original = ydl.extract_info

    def extract_info(self, url, download=False):
        found = original(self, url, download) if url not in errors else ydl.extract_calls.append(url)
        if url in errors:
            raise errors[url]
        return found

    monkeypatch.setattr(ydl, "extract_info", extract_info)
    return errors


def assert_no_song(response, session, code: int, detail: str):
    assert (response.status_code, response.json()["detail"]) == (code, detail)
    assert session.exec(select(Song)).all() == []


def test_first_result_is_used(client, ydl, results):
    results(result("abc"), result("other"))
    response = request_song(client, "  despacito \n")
    assert response.status_code == 200, response.text
    song = response.json()["song"]
    assert (song["title"], song["found_by"], song["source_id"], song["source_url"]) == ("Song ABC", "despacito", video_id("abc"), ABC)
    assert ydl.extract_calls == [SEARCH, ABC]
    assert ydl.download_calls == [ABC]


def test_known_video_uses_its_row(client, session, ydl, results):
    first = request_song(client, ABC).json()["song"]
    ydl.extract_calls.clear()
    results(result("abc"))
    assert metadata(client).json()["song"] == first
    assert first["found_by"] == ABC
    assert ydl.extract_calls == [SEARCH]
    assert len(session.exec(select(Song)).all()) == 1


@pytest.mark.parametrize(
    "bad",
    [
        None,
        result("bad", duration=1801),
        result("bad", live_status="is_live"),
        result("bad", live_status="is_upcoming"),
        result("bad", _type="playlist"),
        result("bad", id="UC" + "x" * 22),
        result("bad", id=None),
    ],
)
def test_result_above_the_limits_is_skipped_with_no_read(client, ydl, results, bad):
    results(bad, result("abc"))
    assert metadata(client).json()["song"]["source_url"] == ABC
    assert ydl.extract_calls == [SEARCH, ABC]


@pytest.mark.parametrize("fields", [{"duration": 1801}, {"live_status": "post_live"}, {"title": None}])
def test_result_that_the_full_metadata_refuses_is_skipped(client, session, ydl, results, fields):
    ydl.infos[video_url("bad")] = info("bad", **fields)
    results(result("bad", duration=None), result("abc"))
    assert metadata(client).json()["song"]["source_url"] == ABC
    assert len(session.exec(select(Song)).all()) == 1


def test_known_song_above_the_limit_is_skipped(client, session, results):
    session.add(Song(title="t", artist=None, found_by="x", source="youtube", source_id=video_id("bad"), source_url=video_url("bad"), duration=1801))
    session.commit()
    results(result("bad"), result("abc"))
    assert metadata(client).json()["song"]["source_url"] == ABC


def test_result_that_is_not_available_is_skipped(client, results):
    results(result("gone"), result("abc"))
    assert metadata(client).json()["song"]["source_url"] == ABC


def test_only_three_results_are_read(client, session, ydl, results):
    results(*[result(name) for name in ("gone1", "gone2", "gone3", "abc")])
    assert_no_song(metadata(client), session, 422, NO_RESULT)
    assert ydl.extract_calls == [SEARCH, *map(video_url, ("gone1", "gone2", "gone3"))]


def test_no_new_try_after_the_time_budget(client, session, ydl, results, monkeypatch):
    monkeypatch.setattr(src.download, "SEARCH_BUDGET_SECONDS", 0)
    results(result("gone"), result("abc"))
    assert_no_song(metadata(client), session, 422, NO_RESULT)
    assert ydl.extract_calls == [SEARCH, video_url("gone")]


@pytest.mark.parametrize("answer", [None, {}, {"entries": []}, {"entries": [result("bad", duration=1801)]}])
def test_no_result_is_422(client, session, ydl, answer):
    ydl.search_result = answer
    assert_no_song(metadata(client), session, 422, NO_RESULT)


def test_no_database_connection_during_the_search(client, ydl, results, monkeypatch):
    used = []
    original = ydl.extract_info

    def extract_info(self, url, download=False):
        used.append(src.db.engine.pool.checkedout())
        return original(self, url, download)

    monkeypatch.setattr(ydl, "extract_info", extract_info)
    results(result("gone"), result("abc"))
    assert metadata(client).status_code == 200
    assert used == [0, 0, 0]


# --- errors of YouTube ---


def test_bot_check_on_the_search_is_400(client, session, ydl):
    ydl.search_error = BOT_ERROR
    assert_no_song(metadata(client), session, 400, BOT_CHECK)


def test_bot_check_on_a_result_is_400(client, session, ydl, results, video_errors):
    results(result("bad"), result("abc"))
    video_errors[video_url("bad")] = BOT_ERROR
    assert_no_song(metadata(client), session, 400, BOT_CHECK)
    assert ydl.extract_calls == [SEARCH, video_url("bad")]


def test_search_failure_is_502(client, ydl):
    ydl.search_error = NETWORK_ERROR
    assert metadata(client).status_code == 502


@pytest.mark.parametrize("error", [NETWORK_ERROR, RATE_LIMIT])
def test_temporary_failure_of_a_result_is_not_no_result(client, results, video_errors, error):
    results(result("bad"))
    video_errors[video_url("bad")] = error
    assert metadata(client).status_code == 502


# --- the search that yt-dlp runs ---


SMUGGLED = "x#__youtubedl_smuggle=%7B%22force_videoid%22%3A+%22x%22%7D"
HOSTILE = [
    "ytsearch50:x",
    "ytsearchall:x",
    "ytsearchdate:x",
    "scsearch:x",
    "a\nytsearch50:x",
    ":ytsearch50:x",
    SMUGGLED,
    "--exec id",
    "%(id)s",
    "file:/etc/passwd",
]
# text for the public search, a refused url for the metadata route
HOSTILE_URLS = ["127.0.0.1/x", "file:///etc/passwd", "http://127.0.0.1/x", f"https://a.example/{SMUGGLED}"]


@pytest.fixture
def real_search(monkeypatch):
    """The real yt-dlp with no network. Gives the (text, count) pairs that reach the YouTube search, and the hosts that a call tried to open."""
    searches, connections = [], []

    def get_results(self, query, n):
        searches.append((query, n))
        return self.playlist_result([], query, query)

    def refuse(*args, **kwargs):
        connections.append(args)
        raise OSError("no network in this test")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", RealYDL)
    monkeypatch.setattr(YoutubeSearchIE, "_get_n_results", get_results)
    # the postgres driver does not use the socket module
    monkeypatch.setattr(RealYDL, "urlopen", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    return searches, connections


@pytest.mark.parametrize("query", HOSTILE)
def test_hostile_text_is_only_text_for_a_request(client, real_search, query):
    response = metadata(client, query)
    assert (response.status_code, response.json()["detail"]) == (422, NO_RESULT)
    assert real_search == ([(query.replace("\n", " "), 10)], [])


@pytest.mark.parametrize("query", [*HOSTILE_URLS, "", " \n"])
def test_hostile_url_or_blank_request_reaches_no_search(client, real_search, query):
    assert metadata(client, query).status_code == 422
    assert real_search == ([], [])


@pytest.mark.parametrize("query", [*HOSTILE, *HOSTILE_URLS])
def test_hostile_text_is_only_text_for_the_public_search(client, real_search, query):
    response = client.get("/song/search", params={"query": query})
    assert (response.status_code, response.json()["results"]) == (200, [])
    assert real_search == ([(query.replace("\n", " "), 5)], [])


@pytest.mark.parametrize("query", ["", " \n", "\x00", "x" * (MAX_QUERY_LENGTH + 1)])
def test_blank_or_long_public_search_is_422(client, real_search, query):
    assert client.get("/song/search", params={"query": query}).status_code == 422
    assert real_search == ([], [])


@pytest.mark.parametrize(("opts", "extractors"), [(REQUEST_SEARCH_OPTS, {"YoutubeSearch"}), (SEARCH_OPTS, {"YoutubeSearch", "Youtube"})])
def test_search_extractors(opts, extractors):
    with RealYDL(opts) as ydl:
        assert set(ydl._ies) == extractors


# --- url or text ---


@pytest.mark.parametrize("query", ["youtube.com/watch?v=x", "evil.com/x", "ftp://a.example/x", "https://a.example/x"])
def test_url_is_never_a_search(client, ydl, query):
    assert metadata(client, query).status_code == 422
    assert ydl.extract_calls == []


def test_blank_query_is_422(client, ydl):
    assert metadata(client, " \n").status_code == 422
    assert ydl.extract_calls == []


def test_maximum_query_length(client, results):
    results(result("abc"))
    assert metadata(client, "x" * MAX_QUERY_LENGTH).status_code == 200
    assert metadata(client, "x" * (MAX_QUERY_LENGTH + 1)).status_code == 422
    assert client.get("/internal/songs/lookup", params={"query": "x" * (MAX_QUERY_LENGTH + 1)}).status_code == 422
