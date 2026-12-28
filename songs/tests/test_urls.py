import pytest
from fastapi import HTTPException

from src.urls import checked_url


@pytest.mark.parametrize("host", ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"])
def test_youtube_hosts_are_accepted(host):
    assert checked_url(f"https://{host}/x?v=abc") == f"https://{host}/x?v=abc"


@pytest.mark.parametrize(
    "query",
    [
        "HTTPS://WWW.YouTube.com/watch?v=aBc",
        "https://www.youtube.com:443/watch?v=aBc",
        "https://www.youtube.com/watch?v=aBc#t=30",
        " https://www.youtube.com/watch?v=aBc\n",
    ],
)
def test_url_is_normalised(query):
    assert checked_url(query) == "https://www.youtube.com/watch?v=aBc"


@pytest.mark.parametrize(
    "query",
    [
        "despacito",
        "",
        "ftp://youtube.com/x",
        "http://",
        "http:///x",
        "http://a.example/x",
        "http://127.0.0.1/x",
        "http://[::1]/x",
        "http://[::1/x",
        "http://media/x",
        "https://youtube.com.example.com/x",
        "https://notyoutube.com/x",
        "https://other.youtube.com/x",
        "https://www.youtube.com./x",
        "https://a.example/youtube.com",
        "https://a.example?youtube.com",
        "https://a.example#youtube.com",
        "https://www.youtube.com@a.example/x",
        "https://user:pw@www.youtube.com/x",
        "https://a.example\\@www.youtube.com/x",
        "https://www.youtube.com\\.a.example/x",
        "https://www.youtube.com/\t@a.example/x",
        "https://www.youtube.com:8080/x",
        "https://www.youtube.com:80/x",
        "https://www.youtube.com:99999/x",
        "https://www.youtube.com:abc/x",
    ],
)
def test_other_urls_are_refused(query):
    with pytest.raises(HTTPException) as err:
        checked_url(query)
    assert err.value.status_code == 422


def test_extra_hosts_from_env(monkeypatch):
    monkeypatch.setenv("SONG_EXTRA_HOSTS", " Media , other.example,")
    assert checked_url("http://media/a.mp3") == "http://media/a.mp3"
    assert checked_url("https://other.example/a") == "https://other.example/a"
    assert checked_url("https://youtu.be/a") == "https://youtu.be/a"
    with pytest.raises(HTTPException):
        checked_url("http://media.example/a.mp3")


def test_empty_extra_hosts_adds_nothing(monkeypatch):
    monkeypatch.setenv("SONG_EXTRA_HOSTS", "")
    with pytest.raises(HTTPException):
        checked_url("http:///a.mp3")
