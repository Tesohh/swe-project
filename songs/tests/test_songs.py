import json
from pathlib import Path

import httpx
import pytest
import yt_dlp
from sqlmodel import select

import src.db
import src.download
from src.models import Song, TaggerResult
from tests.conftest import TAG_RESULT, video_id, video_url
from tests.helpers import download_id, request_song

ABC = video_url("abc")

# keys that the queues service and the frontend read from a song payload
PAYLOAD_KEYS = {
    "id",
    "title",
    "artist",
    "uploader",
    "duration",
    "source_id",
    "source_url",
    "found_by",
    "tagger_result",
    "filename",
}


def download(client, url=ABC):
    return request_song(client, url)


def songs_on_disk() -> list[str]:
    return sorted(path.name for path in src.download.SONGS_DIR.glob("*"))


# --- download ---


def test_download_stores_row_and_file(client, session, ydl):
    response = download(client)
    assert response.status_code == 200
    song = response.json()["song"]
    assert set(song) == PAYLOAD_KEYS
    assert song["title"] == "Song ABC"
    assert song["artist"] == "Chan"  # no artist field, so the uploader
    assert song["source_url"] == ABC
    assert song["found_by"] == ABC
    assert song["source_id"] == video_id("abc")
    assert song["duration"] == 200
    assert song["filename"] == f"{song['id']}.mp3"
    assert songs_on_disk() == [f"{song['id']}.mp3"]
    assert session.get(Song, song["id"]) is not None


def test_download_uses_artist_when_present(client, ydl):
    ydl.infos[ABC]["artist"] = "Real Artist"
    assert download(client).json()["song"]["artist"] == "Real Artist"


def test_download_same_url_reuses_row(client, session, ydl):
    first = download(client).json()["song"]["id"]
    second = download(client).json()["song"]["id"]
    assert first == second
    assert len(session.exec(select(Song)).all()) == 1
    assert ydl.extract_calls == [ABC]
    assert ydl.download_calls == [ABC]


def test_download_reuse_restores_missing_file(client, ydl):
    song_id = download(client).json()["song"]["id"]
    (src.download.SONGS_DIR / f"{song_id}.mp3").unlink()
    assert download(client).status_code == 200
    assert songs_on_disk() == [f"{song_id}.mp3"]
    assert ydl.download_calls == [ABC, ABC]


def test_download_search_text_is_422(client, ydl):
    assert download(client, "despacito").status_code == 422
    assert ydl.extract_calls == []


def test_download_other_host_is_422(client, session, ydl):
    response = download(client, "https://a.example/song.mp3")
    assert response.status_code == 422
    assert response.json()["detail"] == "Only YouTube urls are accepted"
    assert session.exec(select(Song)).all() == []
    assert ydl.extract_calls == []


def test_download_extra_host_from_env(client, ydl, monkeypatch):
    monkeypatch.setenv("SONG_EXTRA_HOSTS", "media")
    ydl.infos["http://media/a.mp3"] = {"id": "a", "title": "a", "duration": 1}
    song = download(client, "http://media/a.mp3").json()["song"]
    # the yt-dlp id of another host is only a file name, so the url is the id
    assert (song["source_id"], song["source_url"]) == ("http://media/a.mp3", "http://media/a.mp3")


def test_download_youtube_uses_only_youtube_extractors(client, ydl):
    download(client)
    assert [opts["allowed_extractors"] for opts in ydl.opts_used] == [["youtube.*"]] * 2


def test_download_unreadable_url_is_400(client, session):
    assert download(client, video_url("nope")).status_code == 400
    assert session.exec(select(Song)).all() == []


def test_download_without_title_is_400(client, session, ydl):
    ydl.infos[ABC] = {"id": "abc"}
    assert download(client).status_code == 400
    assert session.exec(select(Song)).all() == []


@pytest.mark.parametrize("info", [None, {"id": "abc", "title": ""}])
def test_download_without_info_or_empty_title_is_400(client, session, ydl, info):
    ydl.infos[ABC] = info
    assert download(client).status_code == 400
    assert session.exec(select(Song)).all() == []
    assert ydl.download_calls == []


@pytest.mark.parametrize("artist", [None, ""])
def test_download_without_artist_uses_uploader(client, ydl, artist):
    ydl.infos[ABC]["artist"] = artist
    assert download(client).json()["song"]["artist"] == "Chan"


def test_download_reuse_redownload_failure_is_502_and_keeps_row(client, session, ydl):
    song_id = download(client).json()["song"]["id"]
    (src.download.SONGS_DIR / f"{song_id}.mp3").unlink()
    ydl.fail_download.add(ABC)
    assert download(client).status_code == 502
    # the row of a reused song stays, only the partial file goes
    assert session.get(Song, song_id) is not None
    assert songs_on_disk() == []


def test_failed_download_keeps_the_row_for_a_new_try(client, session, ydl):
    ydl.fail_download.add(ABC)
    assert download(client).status_code == 502
    song_id = session.exec(select(Song)).one().id
    assert songs_on_disk() == []

    ydl.fail_download.clear()
    assert download(client).json()["song"]["id"] == song_id
    assert songs_on_disk() == [f"{song_id}.mp3"]
    # the second request uses the row
    assert ydl.extract_calls == [ABC]


def test_metadata_saves_the_row_and_downloads_nothing(client, session, ydl, tagger):
    song = client.post("/internal/songs/metadata", json={"query": ABC}).json()["song"]
    assert (song["title"], song["filename"], song["tagger_result"]) == ("Song ABC", None, None)
    assert session.get(Song, song["id"]) is not None
    assert ydl.download_calls == []
    assert tagger["analyze"].call_count == 0
    # the queue read needs the row before the download
    assert client.get("/internal/songs", params={"ids": [song["id"]]}).json()["songs"] == [song]


def test_download_of_an_unknown_song_is_404(client):
    assert download_id(client, 999).status_code == 404


def test_no_database_connection_during_the_tagging(client, tagger):
    used = []

    def analyze(request):
        used.append(src.db.engine.pool.checkedout())
        return httpx.Response(200, json=TAG_RESULT)

    tagger["analyze"].mock(side_effect=analyze)
    assert download(client).status_code == 200
    assert used == [0]


def test_download_without_file_is_502(client, ydl):
    ydl.write_nothing.add(ABC)
    assert download(client).status_code == 502


# --- tagger ---


def test_tagger_result_is_stored(client, tagger, session):
    song = download(client).json()["song"]
    assert song["tagger_result"] == {
        "p_music": 0.9,
        "quality": "good",
        "genres": TAG_RESULT["genre"],
        "moods": TAG_RESULT["mood"],
        "energy": 0.5,
        "windows": 6,
    }
    request = tagger["analyze"].calls.last.request
    assert request.url.params["top_k"] == "3"
    assert b'filename="' in request.read()

    row = session.get(Song, song["id"])
    assert row.tagger_result_id is not None
    assert list(row.tagger_result.embedding) == TAG_RESULT["embedding"]


def test_low_p_music_is_not_music(client, tagger):
    tagger["analyze"].respond(200, json={**TAG_RESULT, "p_music": 0.1})
    assert download(client).json()["song"]["tagger_result"]["quality"] == "not_music"


def assert_untagged(response, session):
    assert response.status_code == 200
    assert response.json()["song"]["tagger_result"] is None
    assert session.get(Song, response.json()["song"]["id"]).tagger_result_id is None
    assert session.exec(select(TaggerResult)).all() == []


def test_p_music_at_threshold_is_good(client, tagger):
    tagger["analyze"].respond(200, json={**TAG_RESULT, "p_music": 0.5})
    assert download(client).json()["song"]["tagger_result"]["quality"] == "good"


def test_tagger_empty_genre_and_mood_are_empty_dicts(client, tagger):
    tagger["analyze"].respond(200, json={**TAG_RESULT, "genre": {}, "mood": {}})
    result = download(client).json()["song"]["tagger_result"]
    assert (result["genres"], result["moods"], result["quality"]) == ({}, {}, "good")


@pytest.mark.parametrize(("ext", "media_type"), [("opus", b"audio/opus"), ("xyz", b"application/octet-stream")])
def test_tagger_gets_media_type_by_extension(client, tagger, ydl, ext, media_type):
    ydl.ext = ext
    assert download(client).status_code == 200
    body = tagger["analyze"].calls.last.request.read()
    assert b"Content-Type: " + media_type in body


def test_tagger_base_from_env(client, tagger, monkeypatch):
    monkeypatch.setenv("INFERENCE_TAGGER_BASE", "http://tagger.example/")
    route = tagger.post("http://tagger.example/analyze").respond(200, json=TAG_RESULT)
    assert download(client).json()["song"]["tagger_result"]["genres"]["rock"] == 0.8
    assert route.call_count == 1
    assert tagger["analyze"].call_count == 0


def test_tagger_read_error_keeps_song_untagged(client, tagger, monkeypatch):
    def fail(self):
        raise OSError("disk error")

    monkeypatch.setattr(Path, "read_bytes", fail)
    response = download(client)
    assert response.status_code == 200
    assert response.json()["song"]["tagger_result"] is None


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": httpx.ConnectError("down")},
        {"side_effect": httpx.ReadTimeout("slow")},
        {"return_value": httpx.Response(500)},
        {"return_value": httpx.Response(415)},
        {"return_value": httpx.Response(200, text="not json")},
    ],
)
def test_tagger_failure_keeps_song_untagged(client, tagger, session, failure):
    tagger["analyze"].mock(**failure)
    assert_untagged(download(client), session)


@pytest.mark.parametrize(
    "body",
    [
        {"p_music": 0.9},
        {**TAG_RESULT, "genre": ["rock"]},
        {**TAG_RESULT, "embedding": [0.0] * 4},
        {**TAG_RESULT, "embedding": [float("nan")] * 768},
        {**TAG_RESULT, "energy": float("inf")},
        {**TAG_RESULT, "genre": {"rock": float("nan")}},
    ],
)
def test_tagger_bad_json_shape_keeps_song_untagged(client, tagger, session, body):
    # json.dumps writes NaN and Infinity, like a tagger that returns them
    tagger["analyze"].respond(200, content=json.dumps(body), headers={"content-type": "application/json"})
    assert_untagged(download(client), session)


def test_reused_song_is_not_tagged_again(client, tagger):
    download(client)
    download(client)
    assert tagger["analyze"].call_count == 1


def test_reused_untagged_song_is_not_tagged_again_before_retry_time(client, tagger):
    tagger["analyze"].respond(500)
    assert download(client).json()["song"]["tagger_result"] is None
    assert download(client).json()["song"]["tagger_result"] is None
    assert tagger["analyze"].call_count == 1


def test_genres_and_moods_are_sorted_by_certainty(client, tagger):
    tagger["analyze"].respond(200, json={**TAG_RESULT, "genre": {"pop": 0.25, "rock": 0.8, "metal": 0.5}})
    result = download(client).json()["song"]["tagger_result"]
    assert list(result["genres"]) == ["rock", "metal", "pop"]
    assert list(result["moods"]) == ["happy", "energetic", "calm"]


def test_reused_untagged_song_is_tagged_again(client, tagger, monkeypatch):
    monkeypatch.setattr("src.tagger.RETRY_AFTER_SECONDS", 0.0)
    tagger["analyze"].respond(500)
    assert download(client).json()["song"]["tagger_result"] is None
    tagger["analyze"].respond(200, json=TAG_RESULT)
    assert download(client).json()["song"]["tagger_result"]["quality"] == "good"
    assert tagger["analyze"].call_count == 2


# --- info / stream ---


def test_info(client):
    song_id = download(client).json()["song"]["id"]
    response = client.get(f"/song/info/{song_id}")
    assert response.status_code == 200
    assert response.json()["song"]["id"] == song_id


def test_info_unknown_is_404(client):
    assert client.get("/song/info/999").status_code == 404


def test_info_unknown_detail(client):
    assert client.get("/song/info/999").json()["detail"] == "No song with id 999"


def test_info_without_file_has_null_filename(client, session, ydl):
    song = Song(title="t", artist=None, found_by=ABC, source_url=ABC)
    session.add(song)
    session.commit()
    response = client.get(f"/song/info/{song.id}")
    assert response.status_code == 200
    assert response.json()["song"]["filename"] is None
    assert ydl.download_calls == []


def test_stream(client):
    song_id = download(client).json()["song"]["id"]
    response = client.get(f"/song/stream/{song_id}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == (src.download.SONGS_DIR / f"{song_id}.mp3").read_bytes()


def test_stream_range(client):
    song_id = download(client).json()["song"]["id"]
    response = client.get(f"/song/stream/{song_id}", headers={"Range": "bytes=0-9"})
    assert response.status_code == 206
    assert len(response.content) == 10


def test_stream_unknown_is_404(client):
    assert client.get("/song/stream/999").status_code == 404


def test_stream_redownloads_missing_file(client, ydl):
    song_id = download(client).json()["song"]["id"]
    (src.download.SONGS_DIR / f"{song_id}.mp3").unlink()
    assert client.get(f"/song/stream/{song_id}").status_code == 200
    assert ydl.download_calls == [ABC, ABC]


def test_stream_redownload_failure_is_502(client, ydl):
    song_id = download(client).json()["song"]["id"]
    (src.download.SONGS_DIR / f"{song_id}.mp3").unlink()
    ydl.fail_download.add(ABC)
    assert client.get(f"/song/stream/{song_id}").status_code == 502


def test_stream_redownload_checks_the_host(client, session, ydl):
    # a row that is older than the url check
    song = Song(title="t", artist=None, found_by="x", source_url="https://a.example/x.mp3")
    session.add(song)
    session.commit()
    assert client.get(f"/song/stream/{song.id}").status_code == 422
    assert ydl.download_calls == []


def test_stream_redownload_without_file_is_502(client, ydl):
    song_id = download(client).json()["song"]["id"]
    (src.download.SONGS_DIR / f"{song_id}.mp3").unlink()
    ydl.write_nothing.add(ABC)
    assert client.get(f"/song/stream/{song_id}").status_code == 502


@pytest.mark.parametrize(
    ("ext", "media_type"),
    [("m4a", "audio/mp4"), ("OPUS", "audio/opus"), ("flac", "audio/flac"), ("xyz", "application/octet-stream")],
)
def test_stream_media_type_by_extension(client, ydl, ext, media_type):
    ydl.ext = ext
    song_id = download(client).json()["song"]["id"]
    response = client.get(f"/song/stream/{song_id}")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == media_type


def test_stream_existing_file_without_source_url(client, session, ydl):
    song = Song(title="t", artist=None, found_by="x", source_url=None)
    session.add(song)
    session.commit()
    src.download.SONGS_DIR.mkdir(parents=True)
    (src.download.SONGS_DIR / f"{song.id}.mp3").write_bytes(b"audio")
    response = client.get(f"/song/stream/{song.id}")
    assert response.status_code == 200
    assert response.content == b"audio"
    assert ydl.download_calls == []


def test_stream_without_source_url_is_500(client, session):
    song = Song(title="t", artist=None, found_by="x", source_url=None)
    session.add(song)
    session.commit()
    assert client.get(f"/song/stream/{song.id}").status_code == 500


# --- search ---


def test_search(client, ydl):
    ydl.search_result = {
        "entries": [{"title": "A", "webpage_url": ABC, "thumbnail": "t.jpg", "duration": 10, "extra": 1}],
    }
    response = client.get("/song/search", params={"query": "abc"})
    assert response.status_code == 200
    assert response.json()["results"] == [{"title": "A", "url": ABC, "thumbnail": "t.jpg", "duration": 10}]
    assert ydl.extract_calls == ["ytsearch5:abc"]


def test_search_without_results(client, ydl):
    assert client.get("/song/search", params={"query": "abc"}).json()["results"] == []


def test_search_info_without_entries(client, ydl):
    ydl.search_result = {"title": "abc"}
    response = client.get("/song/search", params={"query": "abc"})
    assert response.status_code == 200
    assert response.json()["results"] == []


def test_search_missing_fields_are_null(client, ydl):
    ydl.search_result = {"entries": [{"title": "A"}]}
    results = client.get("/song/search", params={"query": "abc"}).json()["results"]
    assert results == [{"title": "A", "url": None, "thumbnail": None, "duration": None}]


def test_search_without_query_is_422(client, ydl):
    assert client.get("/song/search").status_code == 422
    assert ydl.extract_calls == []


def test_search_ytdlp_error_is_502(client, ydl):
    ydl.search_error = yt_dlp.utils.DownloadError("network error")
    assert client.get("/song/search", params={"query": "abc"}).status_code == 502


def test_search_skips_none_entries(client, ydl):
    ydl.search_result = {"entries": [None, {"title": "A", "webpage_url": ABC}]}
    response = client.get("/song/search", params={"query": "abc"})
    assert response.status_code == 200
    assert [result["title"] for result in response.json()["results"]] == ["A"]


# --- internal ---


def test_public_download_route_does_not_exist(client, ydl):
    assert client.post("/song/download", params={"url": ABC}).status_code == 404
    assert ydl.extract_calls == []


def test_internal_metadata_empty_query_is_422(client):
    assert client.post("/internal/songs/metadata", json={"query": ""}).status_code == 422


def test_internal_songs_by_ids(client):
    song_id = download(client).json()["song"]["id"]
    response = client.get("/internal/songs", params={"ids": [song_id, 999]})
    assert response.status_code == 200
    songs = response.json()["songs"]
    assert [song["id"] for song in songs] == [song_id]
    assert set(songs[0]) == PAYLOAD_KEYS


def test_internal_songs_without_ids(client):
    assert client.get("/internal/songs").json() == {"songs": []}


def test_internal_songs_non_int_id_is_422(client):
    assert client.get("/internal/songs", params={"ids": ["abc"]}).status_code == 422


def test_internal_embeddings(client, tagger, ydl):
    ydl.infos[video_url("def")] = {"id": video_id("def"), "title": "Song DEF"}
    tagged = download(client).json()["song"]["id"]
    tagger["analyze"].respond(500)
    untagged = download(client, video_url("def")).json()["song"]["id"]
    response = client.get("/internal/songs/embeddings", params={"ids": [tagged, untagged, 999]})
    assert response.status_code == 200
    assert sorted(response.json()["embeddings"], key=lambda e: e["song_id"]) == [
        {"song_id": tagged, "embedding": TAG_RESULT["embedding"]},
        {"song_id": untagged, "embedding": None},
    ]


def test_internal_embeddings_without_ids(client):
    assert client.get("/internal/songs/embeddings").json() == {"embeddings": []}
