from pathlib import Path
from typing import Annotated

import yt_dlp
from common.schemas import MAX_QUERY_LENGTH, SongPayload, Status, TaggerResultPayload, errors
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import selectinload
from sqlmodel import col, select

import src.db
from src.download import MEDIA_TYPES, SEARCH_OPTS, download_song, ensure_file, find_song, song_file, song_from_query, song_or_404
from src.models import Song, TaggerResult
from src.urls import search_terms, search_text, source_of
from src.ytdlp import error_text, open_ydl

router = APIRouter(prefix="/song")

# routes for the other services. The gateway does not route /internal, so the browser cannot reach them
internal = APIRouter(prefix="/internal")


class SongResponse(Status):
    """A song and the status of the request."""

    song: SongPayload


class SongEnvelope(BaseModel):
    """A song, for the other services."""

    song: SongPayload


class SongList(BaseModel):
    """Songs, for the other services."""

    songs: list[SongPayload]


class SongLookup(BaseModel):
    """Result of a song lookup, for the other services."""

    song_id: int | None  # null = new song, search terms, or only yt-dlp can find the video id of the url


class SongEmbedding(BaseModel):
    song_id: int
    embedding: list[float] | None  # null = not tagged yet


class SongEmbeddings(BaseModel):
    """Tagger embedding of each song, for the other services."""

    embeddings: list[SongEmbedding]


class SearchResult(BaseModel):
    title: str | None
    url: str | None
    thumbnail: str | None
    duration: float | None


class SearchResponse(Status):
    results: list[SearchResult]


SEARCH_LIMIT = 5  # results of one search


def _by_certainty(scores: dict[str, float]) -> dict[str, float]:
    # JSONB does not keep key order, so sort again
    return dict(sorted(scores.items(), key=lambda item: -item[1]))


def tagger_payload(result: TaggerResult) -> TaggerResultPayload:
    """The tagger result a client sees, genres and moods sorted by certainty desc."""
    payload = TaggerResultPayload.model_validate(result, from_attributes=True)
    return payload.model_copy(update={"genres": _by_certainty(payload.genres), "moods": _by_certainty(payload.moods)})


def song_payload(song: Song, path: Path | None) -> SongPayload:
    """The row fields a client sees, plus the file name it is saved under."""
    return SongPayload(
        id=song.id,
        title=song.title,
        artist=song.artist,
        uploader=song.uploader,
        duration=song.duration,
        source_id=song.source_id,
        source_url=song.source_url,
        found_by=song.found_by,
        tagger_result=tagger_payload(song.tagger_result) if song.tagger_result else None,
        filename=path.name if path else None,
    )


@router.get(
    "/stream/{song_id}",
    response_class=FileResponse,
    responses={200: {"content": {"audio/*": {}}, "description": "The audio file"}, **errors(404, 422, 502)},
)
def stream_song(song_id: int, session: src.db.SessionDep) -> FileResponse:
    """Streams the audio file of a song by its DB id. Supports Range requests for seeking."""
    song = song_or_404(session, song_id)
    # the row exists but the file does not, so the song is downloaded again
    path = ensure_file(session, song)

    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"))


@router.get("/info/{song_id}", responses=errors(404))
def song_info(song_id: int, session: src.db.SessionDep) -> SongResponse:
    """Fields of a song row, plus the file name the audio is saved under."""
    song = song_or_404(session, song_id)
    return SongResponse(song=song_payload(song, song_file(song.id)))


@router.get("/search", responses=errors(422, 502))
def search(query: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_LENGTH)]) -> SearchResponse:
    """Searches the web for songs that match query. Returns up to 5 results, and nothing is downloaded. A url is only text here."""
    text = search_text(query)
    try:
        with open_ydl(SEARCH_OPTS) as ydl:
            info = ydl.extract_info(f"ytsearch{SEARCH_LIMIT}:{text}", download=False)
    except yt_dlp.utils.DownloadError as err:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Search failed: {error_text(err)}") from err

    results = []
    if info and "entries" in info:
        for entry in info["entries"]:
            if entry is None:
                continue
            results.append(
                SearchResult(
                    title=entry.get("title"),
                    url=entry.get("webpage_url"),
                    thumbnail=entry.get("thumbnail"),
                    duration=entry.get("duration"),
                )
            )

    return SearchResponse(results=results)


class MetadataBody(BaseModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)  # url of the song, or search terms


# not async: yt-dlp blocks, so the route runs in a worker thread
@internal.post("/songs/metadata", responses=errors(400, 422, 502))
def song_metadata(body: MetadataBody, session: src.db.SessionDep) -> SongEnvelope:
    """Saves the song that query names, or reuses its row. Checks the limits, and downloads nothing."""
    song = song_from_query(session, body.query)
    return SongEnvelope(song=song_payload(song, song_file(song.id)))


@internal.post("/songs/{song_id}/download", responses=errors(404, 422, 502))
async def download(song_id: int, session: src.db.SessionDep) -> SongEnvelope:
    """Downloads and tags song_id, and answers at the end. A song that is ready gets an immediate answer.

    A failure keeps the row, so the call can be repeated. 422 has a detail for the guest, 502 has one for the log only.
    """
    song = await download_song(session, song_id)
    return SongEnvelope(song=song_payload(song, song_file(song.id)))


@internal.get("/songs/lookup", responses=errors(422))
def lookup_song(session: src.db.SessionDep, query: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_LENGTH)]) -> SongLookup:
    """Id of the song that query names, with no network call and no download. Null for search terms."""
    song = find_song(session, source_of(query)) if search_terms(query) is None else None
    return SongLookup(song_id=song.id if song else None)


@internal.get("/songs")
def songs_by_ids(session: src.db.SessionDep, ids: Annotated[list[int] | None, Query()] = None) -> SongList:
    """Payloads of the songs with these ids. An id that does not exist is left out."""
    if not ids:
        return SongList(songs=[])
    rows = session.exec(select(Song).where(col(Song.id).in_(ids)).options(selectinload(Song.tagger_result))).all()
    return SongList(songs=[song_payload(row, song_file(row.id)) for row in rows])


@internal.get("/songs/embeddings")
def song_embeddings(session: src.db.SessionDep, ids: Annotated[list[int] | None, Query()] = None) -> SongEmbeddings:
    """Tagger embeddings of the songs with these ids. An id that does not exist is left out."""
    if not ids:
        return SongEmbeddings(embeddings=[])
    rows = session.exec(select(Song).where(col(Song.id).in_(ids)).options(selectinload(Song.tagger_result))).all()
    return SongEmbeddings(
        embeddings=[
            SongEmbedding(
                song_id=row.id,
                embedding=list(map(float, row.tagger_result.embedding)) if row.tagger_result else None,
            )
            for row in rows
        ]
    )
