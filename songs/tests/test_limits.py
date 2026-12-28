"""Limits of a song. The tests with real_ydl use the real yt-dlp on a local HTTP server."""

import io
import shutil
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yt_dlp
from sqlmodel import select

import src.download
from src.models import Song
from src.urls import Source
from tests.conftest import video_id, video_url
from tests.helpers import request_song

RealYDL = yt_dlp.YoutubeDL
real_probe = src.download._probe_duration

ABC = video_url("abc")
needs_ffprobe = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe is not installed")


def request(client, url=ABC):
    return request_song(client, url)


def assert_rejected(response, session, detail, rows: int = 0):
    """rows is 1 if the download found the problem, because the row of the metadata call stays."""
    assert response.status_code == 422
    assert response.json()["detail"] == detail
    assert len(session.exec(select(Song)).all()) == rows
    assert list(src.download.SONGS_DIR.glob("*")) == []


# --- metadata ---


@pytest.mark.parametrize(
    ("fields", "detail"),
    [
        ({"duration": 1801}, src.download.TOO_LONG),
        ({"filesize": 200_000_001}, src.download.TOO_LARGE),
        ({"filesize_approx": 200_000_001}, src.download.TOO_LARGE),
        ({"is_live": True}, src.download.LIVE),
        ({"live_status": "is_live"}, src.download.LIVE),
        ({"live_status": "is_upcoming"}, src.download.LIVE),
        ({"live_status": "post_live"}, src.download.LIVE),
        ({"_type": "playlist", "entries": []}, src.download.PLAYLIST),
        ({"_type": "playlist", "title": None}, src.download.PLAYLIST),
    ],
)
def test_metadata_above_a_limit_is_422(client, session, ydl, fields, detail):
    ydl.infos[ABC] |= fields
    assert_rejected(request(client), session, detail)
    assert ydl.download_calls == []


@pytest.mark.parametrize("fields", [{"duration": 1800, "filesize": 200_000_000}, {"live_status": "was_live"}, {"live_status": "not_live"}])
def test_metadata_at_the_limit_is_accepted(client, ydl, fields):
    ydl.infos[ABC] |= fields
    assert request(client).status_code == 200


@pytest.mark.parametrize("message", ["This live event will begin in 3 hours.", "Premieres in 2 days", "Premiere will begin shortly"])
def test_planned_stream_message_is_422(client, session, ydl, monkeypatch, message):
    def fail(self, url, download=False):
        raise yt_dlp.utils.DownloadError(f"ERROR: [youtube] abc: {message}")

    monkeypatch.setattr(ydl, "extract_info", fail)
    assert_rejected(request(client), session, src.download.LIVE)


def test_video_url_with_list_uses_only_the_video(client, ydl):
    assert request(client, f"{ABC}&list=PL1").status_code == 200
    assert ydl.extract_calls == [ABC]
    assert all(opts["noplaylist"] for opts in ydl.opts_used)


def test_reused_song_above_the_limit_is_422_and_keeps_row(client, session):
    song = Song(title="t", artist=None, found_by=ABC, source="youtube", source_id=video_id("abc"), source_url=ABC, duration=1801)
    session.add(song)
    session.commit()
    response = request(client)
    assert (response.status_code, response.json()["detail"]) == (422, src.download.TOO_LONG)
    assert len(session.exec(select(Song)).all()) == 1


# --- file ---


@pytest.mark.parametrize(("probed", "detail"), [(1801.0, src.download.TOO_LONG), (None, src.download.UNKNOWN_DURATION)])
def test_unknown_duration_is_checked_on_the_file(client, session, ydl, monkeypatch, probed, detail):
    del ydl.infos[ABC]["duration"]
    monkeypatch.setattr(src.download, "_probe_duration", lambda path: probed)
    assert_rejected(request(client), session, detail, rows=1)


def test_file_above_the_limit_is_422(client, session, monkeypatch):
    # the fake reports no progress, as some downloaders of yt-dlp
    monkeypatch.setattr(src.download, "MAX_FILE_BYTES", 100)
    assert_rejected(request(client), session, src.download.TOO_LARGE, rows=1)


def wav(seconds: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(1)
        file.setframerate(8000)
        file.writeframes(b"\x80" * 8000 * seconds)
    return buffer.getvalue()


@needs_ffprobe
def test_probe_duration(tmp_path):
    (tmp_path / "a.wav").write_bytes(wav(2))
    assert real_probe(tmp_path / "a.wav") == pytest.approx(2)


@needs_ffprobe
def test_probe_of_a_file_that_is_not_audio_is_none(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"text")
    assert real_probe(tmp_path / "a.mp3") is None


@pytest.fixture
def real_ydl(monkeypatch):
    """The real yt-dlp, and the url of a server with a 5 second song. /unknown.wav has no Content-Length."""
    body = wav(5)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            if "unknown" not in self.path:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except ConnectionError:
                pass  # the client stops a download that is too large

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(yt_dlp, "YoutubeDL", RealYDL)
    # the server has a port, which the check refuses
    monkeypatch.setattr(src.download, "checked_url", lambda url: url)
    monkeypatch.setattr(src.download, "source_of", lambda url: Source("url", url, url))
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("name", ["known.wav", "unknown.wav"])
def test_real_download(client, real_ydl, name):
    response = request(client, f"{real_ydl}/{name}")
    assert response.status_code == 200, response.text
    assert (src.download.SONGS_DIR / response.json()["song"]["filename"]).stat().st_size == len(wav(5))


@pytest.mark.parametrize("name", ["known.wav", "unknown.wav"])
def test_real_download_above_the_limit_is_422(client, session, real_ydl, monkeypatch, name):
    monkeypatch.setattr(src.download, "MAX_FILE_BYTES", 20_000)
    assert_rejected(request(client, f"{real_ydl}/{name}"), session, src.download.TOO_LARGE, rows=1)


def test_progress_hook_stops_during_the_download(client, session, real_ydl, monkeypatch):
    monkeypatch.setattr(src.download, "MAX_FILE_BYTES", 20_000)
    # with no check of the complete file, only the hook can refuse
    monkeypatch.setattr(src.download, "_check_file", lambda path, duration: None)
    assert_rejected(request(client, f"{real_ydl}/unknown.wav"), session, src.download.TOO_LARGE, rows=1)


def test_real_download_checks_the_metadata_again(client, session, real_ydl, monkeypatch):
    monkeypatch.setattr(src.download, "_extract_info", lambda url: {"title": "t", "duration": 5})

    def too_long(info, *, incomplete):
        src.download._check_limits(info | {"duration": 1801})

    monkeypatch.setattr(src.download, "_match_filter", too_long)
    assert_rejected(request(client, f"{real_ydl}/known.wav"), session, src.download.TOO_LONG, rows=1)
