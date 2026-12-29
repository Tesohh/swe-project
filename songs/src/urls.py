"""Tells a url from search terms, checks the urls that yt-dlp may open, and gives the identity of the song that a url names."""

import os
import re
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException, status

YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"})
YOUTUBE = "youtube"
OTHER = "url"  # source of the other hosts. Their yt-dlp ids are not unique, so the url is the id
VIDEO_ID = re.compile(r"[0-9A-Za-z_-]{11}")
# paths with the video id after them, on the hosts of youtube.com
VIDEO_PATHS = frozenset({"shorts", "live", "embed", "v", "e"})
# 11 characters, but not a video
NOT_VIDEO_IDS = frozenset({"videoseries", "live_stream"})
DEFAULT_PORTS = {"http": 80, "https": 443}

# a path, or a query or fragment that is not empty. "What.is.love?" has none
_PATH = r"(?::\d+)?(?:[/\\]|[?#]\S)"
# in all positions of the text: a scheme, or a YouTube host with a path
URL_PART = re.compile(rf"://|^https?:\S|^//\S|(?<![\w.-])(?:{'|'.join(map(re.escape, sorted(YOUTUBE_HOSTS)))})\.?{_PATH}", re.IGNORECASE)
# the full text, with no space: a domain name or an IPv4 address with a path
HOST_WITH_PATH = re.compile(
    rf"(?:[^\s/?#\\@]*@)?(?:(?:[\w-]+\.)+(?:[^\W\d_]{{2,}}|xn--[\w-]+)|\d{{1,3}}(?:\.\d{{1,3}}){{3}})\.?{_PATH}\S*", re.IGNORECASE
)
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _refused(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def _extra_hosts() -> set[str]:
    """Hosts that SONG_EXTRA_HOSTS adds, for the e2e and load tests."""
    return {host.strip().lower() for host in os.environ.get("SONG_EXTRA_HOSTS", "").split(",") if host.strip()}


def is_youtube(url: str) -> bool:
    return urlsplit(url).hostname in YOUTUBE_HOSTS


def search_text(query: str) -> str:
    """Query as text for a search, with single spaces and no control characters. 422 if it is blank."""
    text = " ".join(CONTROL_CHARACTERS.sub(" ", query).split())
    if not text:
        raise _refused("Write the name of a song, or its url")
    return text


def search_terms(query: str) -> str | None:
    """Search terms in query, with single spaces, or None if query looks like a url. 422 if it is blank.

    A text that looks like a url must go through checked_url, and never becomes a search. It is one of these:
    - a text with "://", or one that starts with "http:", "https:" or "//"
    - a text with a YouTube host and a path, eg. "listen to youtu.be/x"
    - one word that is a host with a dot and a path, eg. "evil.com/x". "AC/DC" has no dot, "Mr. Big/x" has a space
    """
    text = query.strip()
    if URL_PART.search(text) or HOST_WITH_PATH.fullmatch(text):
        return None
    return search_text(text)


def checked_url(query: str) -> str:
    """Url for yt-dlp, with a lower case host and no port or fragment. 422 if the host is not accepted."""
    url = query.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise _refused("A song url must start with http:// or https://")

    # url parsers do not agree on these characters, so yt-dlp could open another host
    if "\\" in url or " " in url or not url.isprintable():
        raise _refused("The song url is not valid")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError as err:
        raise _refused("The song url is not valid") from err

    if "@" in parts.netloc or port not in (None, DEFAULT_PORTS[parts.scheme]):
        raise _refused("A song url with a user name or a port is not accepted")
    if host is None or host not in YOUTUBE_HOSTS | _extra_hosts():
        raise _refused("Only YouTube urls are accepted")
    # yt-dlp reads options from the fragment
    return parts._replace(netloc=host, fragment="").geturl()


class Source(NamedTuple):
    """Identity of a song. Two urls with the same source and source_id are the same song."""

    source: str
    source_id: str | None  # None: only yt-dlp can find the id, eg. for a playlist
    url: str  # for yt-dlp and Song.source_url. The standard form when the id is known


def _is_video_id(value: str | None) -> bool:
    return value is not None and VIDEO_ID.fullmatch(value) is not None and value not in NOT_VIDEO_IDS


def youtube_source(video_id: str) -> Source:
    return Source(YOUTUBE, video_id, f"https://www.youtube.com/watch?v={video_id}")


def _video_id(url: str) -> str | None:
    """Video id in a YouTube url, or None if the url does not have one that is complete."""
    parts = urlsplit(url)
    path = parts.path.strip("/").split("/")
    video_id = None
    if parts.hostname == "youtu.be":
        video_id = path[0]
    elif path == ["watch"]:
        video_id = parse_qs(parts.query).get("v", [None])[0]
    elif len(path) > 1 and path[0] in VIDEO_PATHS:
        video_id = path[1]
    return video_id if _is_video_id(video_id) else None


def source_of(query: str) -> Source:
    """Source of the song that query names, with no network call. 422 if the url is not accepted."""
    url = checked_url(query)
    if not is_youtube(url):
        return Source(OTHER, url, url)
    if urlsplit(url).path.startswith("/clip/"):
        # a clip is a part of a video, and its metadata does not name the video
        raise _refused("A clip is not accepted. Use the url of the full song")
    video_id = _video_id(url)
    return Source(YOUTUBE, None, url) if video_id is None else youtube_source(video_id)


def video_source(info: dict) -> Source | None:
    """Source of a YouTube video from its yt-dlp metadata, or None if info does not name a video."""
    return youtube_source(info["id"]) if _is_video_id(info.get("id")) else None


def confirmed_source(source: Source, info: dict) -> Source | None:
    """Source with the video id that yt-dlp found, which is the correct one. None if there is no video id."""
    if source.source != YOUTUBE:
        return source
    return video_source(info)
