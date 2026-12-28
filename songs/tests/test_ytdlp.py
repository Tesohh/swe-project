import logging
import threading

import pytest
import yt_dlp
from sqlmodel import select

from src.models import Song
from src.ytdlp import BOT_CHECK, open_ydl
from tests.conftest import video_url

RealYDL = yt_dlp.YoutubeDL
ABC = video_url("abc")
COOKIE = ".youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tsecret-value"
BOT_ERROR = yt_dlp.utils.DownloadError("ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot. Use --cookies")


def request(client):
    return client.post("/internal/songs/from-url", json={"query": ABC})


@pytest.fixture
def cookies_file(tmp_path, monkeypatch):
    path = tmp_path / "cookies.txt"
    path.write_text(f"# Netscape HTTP Cookie File\n\n{COOKIE}\n")
    path.chmod(0o400)
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(path))
    return path


# --- cookies ---


def test_metadata_download_and_search_use_cookies(client, ydl, cookies_file):
    assert request(client).status_code == 200
    assert client.get("/song/search", params={"query": "abc"}).status_code == 200
    copies = [opts["cookiefile"] for opts in ydl.opts_used]
    assert len(copies) == 3
    assert all(COOKIE in copy.getvalue() for copy in copies)
    # each call has its own copy
    assert len({id(copy) for copy in copies}) == 3


@pytest.mark.parametrize("value", [None, "", "missing.txt", "."])
def test_no_cookies_file_is_no_cookies(client, ydl, monkeypatch, tmp_path, value):
    if value is not None:
        monkeypatch.setenv("YTDLP_COOKIES_FILE", str(tmp_path / value) if value else "")
    assert request(client).status_code == 200
    assert all("cookiefile" not in opts for opts in ydl.opts_used)


def test_real_ydl_reads_cookies_and_keeps_the_file(monkeypatch, cookies_file):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", RealYDL)
    before = cookies_file.read_bytes()
    with open_ydl({"quiet": True}) as ydl:
        assert [(cookie.name, cookie.value) for cookie in ydl.cookiejar] == [("SID", "secret-value")]
        ydl.cookiejar.clear()
    assert cookies_file.read_bytes() == before
    assert [path.name for path in cookies_file.parent.iterdir()] == ["cookies.txt"]


def test_real_ydl_parallel_calls_do_not_share_cookies(monkeypatch, cookies_file):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", RealYDL)
    barrier = threading.Barrier(4)
    counts = []

    def call():
        with open_ydl({"quiet": True}) as ydl:
            barrier.wait(timeout=30)
            counts.append(len(ydl.cookiejar))
            ydl.cookiejar.clear()

    threads = [threading.Thread(target=call) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert counts == [1] * 4


@pytest.mark.parametrize(
    "bad",
    [
        ".youtube.com TRUE / TRUE 0 SID secret-value",
        ".youtube.com\tTRUE\t/\tTRUE\tsoon\tSID\tsecret-value",
        # http.cookiejar puts such a line in its error
        "youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret-value",
        '[{"name": "SID", "value": "secret-value"}]',
    ],
)
def test_bad_line_is_ignored_and_not_logged(monkeypatch, cookies_file, caplog, capfd, bad):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", RealYDL)
    cookies_file.chmod(0o600)
    good = COOKIE.replace("SID\tsecret-value", "OK\t1")
    cookies_file.write_text(f"{bad}\n#HttpOnly_{good}\n")
    with caplog.at_level(logging.DEBUG), open_ydl({}) as ydl:
        assert [cookie.name for cookie in ydl.cookiejar] == ["OK"]
    output = capfd.readouterr()
    assert "secret-value" not in caplog.text + output.out + output.err
    assert "ignored 1 lines" in caplog.text


def test_file_with_no_valid_cookie_is_no_cookies(client, ydl, cookies_file):
    cookies_file.chmod(0o600)
    cookies_file.write_bytes(b"\xff\xfe secret-value")
    assert request(client).status_code == 200
    assert all("cookiefile" not in opts for opts in ydl.opts_used)


# --- bot check ---


def test_bot_check_on_metadata_is_400(client, session, ydl, monkeypatch):
    def fail(self, url, download=False):
        raise BOT_ERROR

    monkeypatch.setattr(ydl, "extract_info", fail)
    response = request(client)
    # queues shows the detail of a 4xx to the guest
    assert (response.status_code, response.json()["detail"]) == (400, BOT_CHECK)
    assert session.exec(select(Song)).all() == []


def test_bot_check_on_download_is_502(client, session, ydl, monkeypatch):
    def fail(self, urls):
        raise BOT_ERROR

    monkeypatch.setattr(ydl, "download", fail)
    response = request(client)
    assert (response.status_code, response.json()["detail"]) == (502, f"Download failed: {BOT_CHECK}")
    assert session.exec(select(Song)).all() == []


def test_bot_check_on_search_is_502(client, ydl):
    ydl.search_error = BOT_ERROR
    response = client.get("/song/search", params={"query": "abc"})
    assert (response.status_code, response.json()["detail"]) == (502, f"Search failed: {BOT_CHECK}")
