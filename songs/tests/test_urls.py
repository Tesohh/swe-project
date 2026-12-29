import pytest
from fastapi import HTTPException

from src.urls import Source, checked_url, confirmed_source, search_terms, source_of, youtube_source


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


# --- url or search terms ---


@pytest.mark.parametrize(
    "query",
    [
        "despacito",
        "AC/DC Back in Black",
        "AC/DC",
        "Mr. Brightside",
        "Re: Stacks",
        "Mr./Mrs. Smith",
        "Mr. Big/To Be With You",
        "St.Vincent/David Byrne - Who",
        "N.W.A/Eazy-E",
        "R.E.M./U2",
        "will.i.am",
        "What.is.love?",
        "What is love? #1",
        "50/50",
        "1.5/2",
        "24/7: Live 20:15",
        "HTTP: The Song",
        "deadmau5.com",
        "ytsearch50:x",
        "scsearch:x",
        "\u0442\u0430\u0442\u0443/\u043d\u0430\u0441 \u043d\u0435 \u0434\u043e\u0433\u043e\u043d\u044f\u0442",
    ],
)
def test_text_is_search_terms(query):
    assert search_terms(query) == query


@pytest.mark.parametrize(
    "query",
    [
        "https://www.youtube.com/watch?v=aBc",
        " HTTPS://a.example ",
        "http:a.example",
        "ftp://a.example/x",
        "file:///etc/passwd",
        "//a.example/x",
        "listen: https://youtu.be/x",
        "youtube.com/watch?v=x",
        "WWW.YouTube.com/watch?v=x",
        "youtube.com:443/watch?v=x",
        "youtube.com./watch?v=x",
        "youtu.be/x",
        "listen to youtu.be/x now",
        "\u200byoutu.be/x",
        "evil.com/x",
        "evil.com/",
        "evil.com?x",
        "evil.com#x",
        "evil.com\\x",
        "evil.com:8080/x",
        "a@evil.com/x",
        "xn--e1afmkfd.xn--p1ai/x",
        "127.0.0.1/x",
        # a wrong match: a text with this form needs a space
        "St.Vincent/Digital",
    ],
)
def test_text_that_looks_like_a_url_is_not_search_terms(query):
    assert search_terms(query) is None


def test_search_terms_have_single_spaces():
    assert search_terms("  a\tb\x00\n  c ") == "a b c"


@pytest.mark.parametrize("query", ["", " \n", "\x00"])
def test_blank_query_is_refused(query):
    with pytest.raises(HTTPException) as err:
        search_terms(query)
    assert err.value.status_code == 422


# --- identity ---

ID = "aB3-_xYz789"


@pytest.mark.parametrize(
    "query",
    [
        f"https://www.youtube.com/watch?v={ID}",
        f"http://youtube.com/watch?v={ID}",
        f"https://m.youtube.com/watch?v={ID}",
        f"https://music.youtube.com/watch?v={ID}&si=x",
        f"https://www.youtube.com/watch/?v={ID}",
        f"https://www.youtube.com/watch?v={ID}&list=PL1&index=2&t=30s",
        f"https://www.youtube.com/watch?si=x&list=PL1&v={ID}",
        f"https://youtu.be/{ID}",
        f"https://youtu.be/{ID}/",
        f"https://youtu.be/{ID}?si=x&t=30",
        f"https://YOUTU.be/{ID}#t=30",
        f"https://www.youtube.com/shorts/{ID}?feature=share",
        f"https://www.youtube.com/live/{ID}?si=x",
        f"https://www.youtube.com/embed/{ID}?autoplay=1",
        f"https://www.youtube.com/v/{ID}",
    ],
)
def test_all_url_forms_have_one_source(query):
    assert source_of(query) == Source("youtube", ID, f"https://www.youtube.com/watch?v={ID}")


def test_video_id_is_case_sensitive():
    assert source_of(f"https://youtu.be/{ID}") != source_of(f"https://youtu.be/{ID.lower()}")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PL1",
        "https://www.youtube.com/@channel",
        "https://www.youtube.com/embed/videoseries?list=PL1",
        "https://www.youtube.com/embed/live_stream?channel=x",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/watch?v=",
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={ID}x",
        f"https://www.youtube.com/watch?vv={ID}",
        f"https://www.youtube.com/playlist?v={ID}",
        "https://www.youtube.com/shorts",
        "https://youtu.be",
    ],
)
def test_url_without_a_video_id(url):
    assert source_of(url) == Source("youtube", None, url)


def test_other_host_keeps_the_full_url(monkeypatch):
    monkeypatch.setenv("SONG_EXTRA_HOSTS", "media")
    url = f"http://media/watch?v={ID}"
    assert source_of(url) == Source("url", url, url)
    assert confirmed_source(source_of(url), {"id": ID}) == Source("url", url, url)


def test_confirmed_source_uses_the_id_of_ytdlp():
    assert confirmed_source(youtube_source("x" * 11), {"id": ID}) == youtube_source(ID)


def test_clip_is_refused():
    with pytest.raises(HTTPException) as err:
        source_of("https://www.youtube.com/clip/UgkxClip")
    assert (err.value.status_code, err.value.detail) == (422, "A clip is not accepted. Use the url of the full song")


@pytest.mark.parametrize("info", [{}, {"id": None}, {"id": "not a video id"}])
def test_confirmed_source_without_a_video_id_is_none(info):
    assert confirmed_source(youtube_source(ID), info) is None
