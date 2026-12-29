"""Opens yt-dlp with the optional YouTube cookies of the operator."""

import io
import logging
import os
import re
from pathlib import Path

import yt_dlp
from yt_dlp.networking.exceptions import RequestError

log = logging.getLogger(__name__)

COOKIE_HEADER = "# Netscape HTTP Cookie File\n"
BOT_CHECK = "YouTube asks for a bot check. The operator must add or renew the YouTube cookies"


def _valid_cookie(line: str) -> bool:
    """True if yt-dlp can read the line. It writes a line that it cannot read to the log, with the cookie value."""
    fields = line.removeprefix("#HttpOnly_").split("\t")
    if len(fields) != 7 or fields[0].startswith("#"):
        return False
    domain, subdomains, _, _, expires, _, _ = fields
    return (subdomains == "TRUE") == domain.startswith(".") and re.fullmatch(r"([0-9]{1,15}(\.[0-9]+)?)?", expires) is not None


def _cookies() -> io.StringIO | None:
    """Private copy in memory of the file YTDLP_COOKIES_FILE, or None if there are no cookies.

    yt-dlp writes the cookies back at the end of a call. The copy keeps the file unchanged and parallel calls apart.
    """
    name = os.environ.get("YTDLP_COOKIES_FILE")
    if not name or not Path(name).is_file():
        return None
    try:
        lines = Path(name).read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError) as err:
        log.warning("cannot read the cookies file: %s", type(err).__name__)
        return None

    valid = [line for line in lines if _valid_cookie(line)]
    comments = [line for line in lines if not line.strip() or (line.startswith("#") and not line.startswith("#HttpOnly_"))]
    ignored = len(lines) - len(valid) - len(comments)
    if ignored:
        log.warning("ignored %d lines of the cookies file that are not in Netscape format", ignored)
    return io.StringIO(COOKIE_HEADER + "".join(f"{line}\n" for line in valid)) if valid else None


def open_ydl(opts: dict) -> yt_dlp.YoutubeDL:
    """YoutubeDL with opts, and with the cookies if there are any."""
    cookies = _cookies()
    return yt_dlp.YoutubeDL(opts if cookies is None else {**opts, "cookiefile": cookies})


def is_bot_check(err: Exception) -> bool:
    return "not a bot" in str(err)


def is_temporary(err: Exception) -> bool:
    """True if YouTube did not answer or limits the session. The video can be available."""
    cause = (getattr(err, "exc_info", None) or (None, None))[1]
    return "rate-limited" in str(err) or any(isinstance(error, RequestError) for error in (cause, getattr(cause, "cause", None)))


def error_text(err: Exception) -> str:
    """Text of a yt-dlp error for a client."""
    if is_bot_check(err):
        log.warning("YouTube asks for a bot check. Add or renew the file YTDLP_COOKIES_FILE, see README.md")
        return BOT_CHECK
    return str(err)
