"""User side of the queue: the queue read, requests, and votes."""

from typing import Literal

from common.schemas import MAX_QUERY_LENGTH, errors
from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlmodel import select

import src.db
from src.access import NeedsRoomAccess, RoomAccessDep
from src.events import events
from src.guest import GuestDep
from src.models import RoomBan
from src.queue.downloads import downloads
from src.queue.order import (
    check_request,
    clear_vote,
    history_of,
    order_of,
    pending_of,
    rejected_of,
    request_entry,
    required_id,
    room_or_404,
    set_vote,
)
from src.queue.payload import build_entries, single_payload
from src.schemas import EntryResponse, QueueView
from src.songs import known_song_id, song_metadata

router = APIRouter(prefix="/room")

# every queue route is nested under its room, because a room owns one queue


class RequestBody(BaseModel):
    """The song that a guest asks for."""

    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)  # url of the song, or search terms


@router.get("/{room_id}/queue", responses=errors(403, 404, 502))
async def get_queue(session: src.db.SessionDep, guest_id: GuestDep, access: RoomAccessDep, room_id: int) -> QueueView:
    """The play order, the requests that wait, the rejected requests, the history, and the banlist of room_id.

    `rejected` has the requests of the caller. The host also gets the entries of all guests that the host can accept (`can_accept`).
    """
    # one snapshot for all lists, or an entry that changes its state during the read could be in none of them
    session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    room_or_404(session, room_id)
    banned_songs = session.exec(select(RoomBan).where(RoomBan.room_id == room_id)).all()
    return QueueView(
        order=await build_entries(session, order_of(session, room_id), guest_id),
        pending=await build_entries(session, pending_of(session, room_id), guest_id),
        rejected=await build_entries(session, rejected_of(session, room_id, guest_id, is_host=access is not None and access.is_host), guest_id),
        history=await build_entries(session, history_of(session, room_id), guest_id),
        banned=[row.song_id for row in banned_songs],
    )


@router.post(
    "/{room_id}/queue/request",
    status_code=status.HTTP_201_CREATED,
    responses=errors(400, 403, 404, 409, 422, 502),
)
async def request_song(
    session: src.db.SessionDep,
    guest_id: GuestDep,
    access: RoomAccessDep,
    room_id: int,
    body: RequestBody,
) -> EntryResponse:
    """Requests the song that query names, with an upvote of the caller. Does not wait for the download.

    A new song, or a song that was rejected before, gives a `downloading` entry. After the download the entry becomes
    `queued` (the last place in the order), `requested` (the host decides) or `rejected` (see `reject_reason`):
    the download failed, the song is not music, or it does not fit the room description. The description is not checked for the host.
    A song that is already in the queue only gets the vote. A song from the history goes back to the order.
    409 if the song is banned, or if the guest is at the limit of open requests. At the limit, a request that only votes still works.
    """
    room_or_404(session, room_id)
    is_host = access is not None and access.is_host
    session.commit()  # gives the connection back to the pool, because the metadata call can be long
    known_id = await known_song_id(body.query)
    if known_id is not None:
        # before the metadata call. request_entry checks again, because the room can change during the call
        # a song with no known id can be in the queue too, so only request_entry can check it
        check_request(session, room_id, known_id, guest_id, is_host=is_host)
        session.commit()
    song = await song_metadata(body.query)
    song_id = required_id(song["id"], "song")

    entry_id, new_state = request_entry(session, room_id, song_id, guest_id, is_host=is_host)
    if new_state is None:
        events.publish(room_id, {"topic": "queue", "type": "voted", "entry_id": entry_id, "weight": 1})
    else:
        events.publish(room_id, {"topic": "queue", "type": new_state, "entry_id": entry_id})
    if new_state == "downloading":
        downloads.start(room_id, entry_id, song_id)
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
