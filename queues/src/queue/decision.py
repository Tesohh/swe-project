"""Client of the decision model (llama.cpp, System One API). It answers if a song breaks a music rule in the description of a room."""

import asyncio
import logging
import math
import os

from common.http import base_url, call
from fastapi import HTTPException

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 30.0  # the model answers one request at a time, and MAX_DOWNLOADS songs can wait for it
CUTOFF = 0.5  # a song with a higher probability to break a rule does not fit the room

# the full state must fit in the context of the model (-c in docker-compose.yml)
MAX_DESCRIPTION = 1000
MAX_NAME = 200  # title and artist
TOP_LABELS = 3

# yes means that the song does not fit. A description with no music rule must not reject songs
QUESTIONS = {"breaks_rule": {"type": "noul", "instructions": "Does this song break a music rule in the room description?"}}


def _line(text: str, limit: int) -> str:
    """text on one line, with a maximum of limit characters. It comes from guests or from YouTube, so it must not add lines."""
    return " ".join(text.split())[:limit].rstrip()


def _name(text: str) -> str:
    return _line(text, MAX_NAME).replace('"', "'")  # a double quote would end the title


def _labels(scores: dict[str, float]) -> str:
    top = sorted(scores.items(), key=lambda item: -item[1])[:TOP_LABELS]
    return ", ".join(f"{label} {score:.0%}" for label, score in top) or "none"


def decision_body(description: str, song: dict) -> dict:
    """Request body for a tagged song. The wording was measured on songs and descriptions in 5 languages, so measure it again after a change."""
    tags = song["tagger_result"]
    artist = f" by {_name(song['artist'])}" if song["artist"] else ""
    state = (
        f"Room description: {_line(description, MAX_DESCRIPTION)}\n\n"
        f'Song: "{_name(song["title"])}"{artist}\n'
        "Audio analysis (confidence of each label, the values do not add up to 100%):\n"
        f"- genres: {_labels(tags['genres'])}\n"
        f"- moods: {_labels(tags['moods'])}\n"
        f"- energy: {tags['energy']:.0%} (0% = calm, 100% = intense)\n"
    )
    return {"state": state, "questions": QUESTIONS}


def _probability(answer: dict) -> float:
    """The probability that the song breaks a rule, from an answer of the model, or ValueError."""
    value = answer["answers"]["breaks_rule"]["noul"]
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("not a probability")
    return value


def enabled() -> bool:
    return bool(base_url("DECISION_BASE", ""))


async def fits_room(description: str, song: dict) -> bool | None:
    """True if the model says that song breaks no music rule in description. None if the model gives no usable answer, for any reason."""
    key = os.environ.get("DECISION_API_KEY", "").strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            response = await call(
                "decision",
                "POST",
                f"{base_url('DECISION_BASE', '')}/v1/systemone",
                json=decision_body(description, song),
                headers=headers,
                timeout=TIMEOUT_SECONDS,
            )
        probability = _probability(response.json())
    except Exception as err:  # noqa: BLE001
        # only the type or the status, because the text can contain request data
        reason = err.status_code if isinstance(err, HTTPException) else type(err).__name__
        log.warning("no decision for song %s, so it is accepted: %s", song.get("id"), reason)
        return None
    log.info("decision for song %s: breaks a rule with probability %.2f", song.get("id"), probability)
    return probability <= CUTOFF
