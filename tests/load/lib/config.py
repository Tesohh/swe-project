"""Settings from the environment, and the guard that stops a run on a remote server by mistake."""

import os
import sys
from urllib.parse import urlparse

TARGET_HOST = os.environ.get("TARGET_HOST", "http://host.docker.internal:8080")
LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "host.docker.internal"}

SONG_URLS = [url.strip() for url in os.environ.get("SONG_URLS", "http://media/tone-1.mp3,http://media/tone-2.mp3,http://media/tone-3.mp3").split(",") if url.strip()]

POOL_ROOMS = int(os.environ.get("POOL_ROOMS", "5"))
# songs that each pool room gets. A value above len(SONG_URLS) is cut to len(SONG_URLS)
POOL_QUEUE_SIZE = min(int(os.environ.get("POOL_QUEUE_SIZE", "3")), len(SONG_URLS))
# share of the guests that join the first room of the pool
HOT_ROOM_SHARE = float(os.environ.get("HOT_ROOM_SHARE", "0.5"))
SSE_HOLD_SECONDS = float(os.environ.get("SSE_HOLD_SECONDS", "60"))

PASSWORD = "load-password"
TOKEN_COOKIE = "jwt-token"
GUEST_COOKIE = "guest-session"
PREFIX = "load"


def is_local() -> bool:
    return urlparse(TARGET_HOST).hostname in LOCAL_HOSTNAMES


def host_header() -> str:
    """Host header for every request. Caddyfile.dev answers only for localhost."""
    return os.environ.get("HOST_HEADER") or ("localhost" if is_local() else "")


def guard() -> None:
    """Stops the run if the target is not local and CONFIRM_PROD is not yes."""
    if not is_local() and os.environ.get("CONFIRM_PROD") != "yes":
        sys.exit(
            f"Refused: {TARGET_HOST} is not a local host. The run creates users and rooms there. Set CONFIRM_PROD=yes and SONG_URLS to continue."
        )
    if not is_local() and "SONG_URLS" not in os.environ:
        sys.exit("Refused: set SONG_URLS to real song urls. The default urls need the local media container.")
