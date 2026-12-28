"""Client of the songs service. The queues service keeps only song ids."""

import httpx
from common.http import base_url, call
from fastapi import HTTPException, status

# a download and the tagger can be slow, and a parallel download of the same song comes first
DOWNLOAD_TIMEOUT_SECONDS = 600.0
METADATA_TIMEOUT_SECONDS = 60.0


class SongsUnreachable(Exception):
    """The songs service is down or stopped during the call, so the same call can work later."""


def _base() -> str:
    return base_url("SONGS_BASE", "http://songs:8000")


async def known_song_id(query: str) -> int | None:
    """Id of the song that query names, or None if the songs service does not know it. Downloads nothing."""
    response = await call("songs", "GET", f"{_base()}/internal/songs/lookup", params={"query": query})
    return response.json()["song_id"]


async def song_metadata(query: str) -> dict:
    """Payload of the song that query names. The songs service saves a new song, but does not download it."""
    response = await call("songs", "POST", f"{_base()}/internal/songs/metadata", json={"query": query}, timeout=METADATA_TIMEOUT_SECONDS)
    return response.json()["song"]


async def download_song(song_id: int) -> dict:
    """Payload of song_id after its download and its tagging. SongsUnreachable if the service is down."""
    try:
        response = await call("songs", "POST", f"{_base()}/internal/songs/{song_id}/download", timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except HTTPException as err:
        if isinstance(err.__cause__, (httpx.NetworkError, httpx.ConnectTimeout, httpx.RemoteProtocolError)):
            raise SongsUnreachable from err
        raise
    return response.json()["song"]


async def songs_by_id(ids: list[int]) -> dict[int, dict]:
    """Song payloads by song id. A missing song is a data error, so it is a 502."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    response = await call("songs", "GET", f"{_base()}/internal/songs", params={"ids": wanted})
    found = {song["id"]: song for song in response.json()["songs"]}
    for song_id in wanted:
        if song_id not in found:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Song {song_id} is missing")
    return found
