"""Check of the urls that yt-dlp may open."""

import os
from urllib.parse import urlsplit

from fastapi import HTTPException, status

YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"})
DEFAULT_PORTS = {"http": 80, "https": 443}


def _refused(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def _extra_hosts() -> set[str]:
    """Hosts that SONG_EXTRA_HOSTS adds, for the e2e and load tests."""
    return {host.strip().lower() for host in os.environ.get("SONG_EXTRA_HOSTS", "").split(",") if host.strip()}


def is_youtube(url: str) -> bool:
    return urlsplit(url).hostname in YOUTUBE_HOSTS


def checked_url(query: str) -> str:
    """Url for yt-dlp, with a lower case host and no port or fragment. 422 if the host is not accepted."""
    url = query.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise _refused("Only a song url is accepted for now")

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
