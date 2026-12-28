"""User side of the queue: the queue read, requests, and votes."""

from typing import Literal

from common.schemas import errors
from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlmodel import select

import src.db
from src.access import NeedsRoomAccess
from src.events import events
from src.guest import GuestDep
from src.models import RoomBan
from src.queue.order import (
    clear_vote,
    history_of,
    order_of,
    refuse_banned,
    request_entry,
    required_id,
    room_or_404,
    set_vote,
)
from src.queue.payload import build_entries, pending_of, single_payload
from src.schemas import EntryResponse, QueueView
from src.songs import known_song_id, song_from_url

router = APIRouter(prefix="/room")

# every queue route is nested under its room, because a room owns one queue


class RequestBody(BaseModel):
    """The song that a guest asks for."""

    query: str = Field(min_length=1)  # url of the song, a search text comes later


@router.get("/{room_id}/queue", dependencies=[NeedsRoomAccess], responses=errors(403, 404, 502))
async def get_queue(session: src.db.SessionDep, guest_id: GuestDep, room_id: int) -> QueueView:
    """The play order, the requests that wait for the audio model, the history, and the banlist of room_id."""
    room_or_404(session, room_id)
    banned_songs = session.exec(select(RoomBan).where(RoomBan.room_id == room_id)).all()
    return QueueView(
        order=await build_entries(session, order_of(session, room_id), guest_id),
        pending=await build_entries(session, pending_of(session, room_id), guest_id),
        history=await build_entries(session, history_of(session, room_id), guest_id),
        banned=[row.song_id for row in banned_songs],
    )


@router.post(
    "/{room_id}/queue/request",
    status_code=status.HTTP_201_CREATED,
    dependencies=[NeedsRoomAccess],
    responses=errors(400, 403, 404, 409, 422, 502),
)
async def request_song(
    session: src.db.SessionDep,
    guest_id: GuestDep,
    room_id: int,
    body: RequestBody,
) -> EntryResponse:
    """Adds a requested entry for the song that query names, voted up by guest_id."""
    room_or_404(session, room_id)
    session.commit()  # gives the connection back to the pool, because the calls to songs can be long
    known_id = await known_song_id(body.query)
    if known_id is not None:
        # before the download. request_entry checks again, because the host can ban the song during the download
        refuse_banned(session, room_id, known_id)
        session.commit()
    song = await song_from_url(body.query)  # the songs service downloads the song if it is new
    song_id = required_id(song["id"], "song")

    # the audio model gate goes here: a song whose quality is not good never reaches the queue
    entry_id = required_id(request_entry(session, room_id, song_id, guest_id).id, "queue entry")

    events.publish(room_id, {"topic": "queue", "type": "requested", "entry_id": entry_id})
    return EntryResponse(entry=await single_payload(session, room_id, entry_id, guest_id))


@router.put("/{room_id}/queue/vote/{item_id}", dependencies=[NeedsRoomAccess], responses=errors(403, 404, 502))
async def vote_entry(
    session: src.db.SessionDep,
    guest_id: GuestDep,
    room_id: int,
    item_id: int,
    direction: Literal["up", "down"] = "up",
) -> EntryResponse:
    """Votes entry item_id for guest_id. direction up stores +1, direction down stores -1."""
    room_or_404(session, room_id)
    weight = 1 if direction == "up" else -1
    set_vote(session, room_id, item_id, guest_id, weight)
    events.publish(room_id, {"topic": "queue", "type": "voted", "entry_id": item_id, "weight": weight})
    return EntryResponse(entry=await single_payload(session, room_id, item_id, guest_id))


@router.delete("/{room_id}/queue/vote/{item_id}", dependencies=[NeedsRoomAccess], responses=errors(403, 404, 502))
async def vote_clear(session: src.db.SessionDep, guest_id: GuestDep, room_id: int, item_id: int) -> EntryResponse:
    """Removes the vote of guest_id on entry item_id, so the entry scores 0."""
    room_or_404(session, room_id)
    clear_vote(session, room_id, item_id, guest_id)
    events.publish(room_id, {"topic": "queue", "type": "unvoted", "entry_id": item_id})
    return EntryResponse(entry=await single_payload(session, room_id, item_id, guest_id))
