"""Tags a downloaded song with the tagger (inference) service.

The tagger is slow and may be down. A failure never blocks a download: the song stays untagged.
"""

import asyncio
import logging
import math
import time
from pathlib import Path

import httpx
from common.http import base_url
from sqlmodel import Session

from src.models import EMBEDDING_DIM, Song, TaggerResult

log = logging.getLogger(__name__)

TAGGER_TIMEOUT_SECONDS = 120.0
MIN_P_MUSIC = 0.5  # below this the audio is not music
TOP_K = 3  # genres and moods kept per song
RETRY_AFTER_SECONDS = 600.0  # a song whose tagging failed is not tagged again before this

_failed_at: dict[int, float] = {}  # song id -> monotonic time of the last failed tagging


def retry_due(song_id: int | None) -> bool:
    """True when song_id has no recent failed tagging."""
    failed_at = _failed_at.get(song_id) if song_id is not None else None
    return failed_at is None or time.monotonic() - failed_at >= RETRY_AFTER_SECONDS


async def tag_song(session: Session, song: Song, path: Path, media_type: str) -> None:
    """Stores the tagger result of the audio file at path as the TaggerResult of song."""
    url = f"{base_url('INFERENCE_TAGGER_BASE', 'http://inference:8000')}/analyze"
    try:
        audio = await asyncio.to_thread(path.read_bytes)
        async with httpx.AsyncClient(timeout=TAGGER_TIMEOUT_SECONDS) as client:
            response = await client.post(
                url,
                files={"file": (path.name, audio, media_type)},
                params={"top_k": TOP_K},
            )
        response.raise_for_status()
        result = response.json()
        tagger_result = TaggerResult(
            p_music=float(result["p_music"]),
            quality="good" if result["p_music"] >= MIN_P_MUSIC else "not_music",
            genres={str(tag): float(p) for tag, p in result["genre"].items()},
            moods={str(tag): float(p) for tag, p in result["mood"].items()},
            energy=float(result["energy"]),
            windows=int(result["windows"]),
            embedding=[float(x) for x in result["embedding"]],
        )
        if len(tagger_result.embedding) != EMBEDDING_DIM:
            raise ValueError(f"embedding has {len(tagger_result.embedding)} values, not {EMBEDDING_DIM}")
        numbers = [tagger_result.p_music, tagger_result.energy, *tagger_result.genres.values(), *tagger_result.moods.values()]
        # postgres rejects NaN and Infinity in vector and JSONB columns
        if not all(map(math.isfinite, numbers + tagger_result.embedding)):
            raise ValueError("tagger result has a value that is not finite")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OSError) as err:
        log.warning("could not tag song %s: %s", song.id, err)
        if song.id is not None:
            _failed_at[song.id] = time.monotonic()
        return

    if song.id is not None:
        _failed_at.pop(song.id, None)
    session.refresh(song)
    if song.tagger_result_id is not None:
        # a parallel request tagged the song first
        return
    song.tagger_result = tagger_result
    session.add(song)
    session.commit()
    session.refresh(song)
