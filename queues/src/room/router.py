"""Room routes: create, edit, delete, join, read, and the live event stream."""

import asyncio
from collections.abc import AsyncIterable

from common.auth import CurrentUserDep, get_password_hash, verify_password
from common.schemas import Status, errors
from fastapi import APIRouter, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel
from sqlmodel import select

import src.db
import src.models
from src.access import RoomAccess, RoomAccessDep, grant_access
from src.events import events
from src.models import Room
from src.queue.order import owned_room, required_id, room_or_404
from src.schemas import RoomCreated, RoomPublic

router = APIRouter(prefix="/room")

BCRYPT_MAX_BYTES = 72


def room_password_hash(password: str | None) -> str | None:
    """Hash of a new room password, or None for an open room. 422 if bcrypt cannot use the full password."""
    if not password:
        return None
    if len(password.encode()) > BCRYPT_MAX_BYTES or "\0" in password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"The password must be at most {BCRYPT_MAX_BYTES} bytes, with no NUL character")
    return get_password_hash(password)


class CreateRoomBody(BaseModel):
    """Fields of a new room."""

    name: str
    password: str | None = None
    description: str | None = None


@router.post("/create", status_code=status.HTTP_201_CREATED, responses=errors(401, 403, 409))
def create_room(
    session: src.db.SessionDep,
    user: CurrentUserDep,
    body: CreateRoomBody,
) -> RoomCreated:
    """Creates a room that user hosts. The name must be new. A password is optional."""
    existing = session.exec(select(src.models.Room).where(src.models.Room.name == body.name)).first()
    if existing:
        raise HTTPException(status_code=409, detail="Room already exists")

    room = src.models.Room(
        name=body.name,
        user_id=required_id(user.id, "user"),
        password_hash=room_password_hash(body.password),
        description=body.description,
    )
    session.add(room)
    session.commit()
    session.refresh(room)

    return RoomCreated(room_id=room.id)


def room_public(room: Room) -> RoomPublic:
    """The fields of a room that a client sees. The password hash stays here."""
    return RoomPublic(
        id=room.id,
        name=room.name,
        user_id=room.user_id,
        description=room.description,
        is_password_protected=room.password_hash is not None,
    )


class EditRoomBody(BaseModel):
    """Fields to change. A field that is not sent stays the same."""

    name: str | None = None
    password: str | None = None
    description: str | None = None


@router.put("/edit/{room_id}", responses=errors(401, 403, 404, 409))
def edit_room(session: src.db.SessionDep, user: CurrentUserDep, room_id: int, body: EditRoomBody) -> RoomCreated:
    """Changes the name, password or description of room_id, host only. A field that is not sent stays the same. An empty password removes the password."""
    room = owned_room(session, room_id, user)

    if body.name is not None and body.name != room.name:
        clash = session.exec(select(src.models.Room).where(src.models.Room.name == body.name)).first()
        if clash:
            raise HTTPException(status_code=409, detail="Room already exists")
        room.name = body.name

    if body.password is not None:
        room.password_hash = room_password_hash(body.password)

    if body.description is not None:
        room.description = body.description

    session.add(room)
    session.commit()
    session.refresh(room)
    events.publish(room_id, {"topic": "room", "type": "edited"})
    return RoomCreated(room_id=room.id)


@router.delete("/delete/{room_id}", responses=errors(401, 403, 404))
def delete_room(session: src.db.SessionDep, user: CurrentUserDep, room_id: int) -> Status:
    """Deletes room_id with its queue, votes and bans, host only."""
    room = owned_room(session, room_id, user)
    session.delete(room)
    session.commit()
    events.publish(room_id, {"topic": "room", "type": "deleted"})
    return Status()


@router.get("/mine", responses=errors(401, 403))
def get_my_rooms(user: CurrentUserDep, session: src.db.SessionDep) -> list[RoomPublic]:
    """The rooms that user hosts."""
    rooms = session.exec(select(Room).where(Room.user_id == user.id)).all()

    return [room_public(room) for room in rooms]


class JoinRoomBody(BaseModel):
    """The password that a guest enters."""

    password: str


# not async: bcrypt is slow, so the route runs in a worker thread
@router.post("/{room_id}/join", responses=errors(403, 404))
def join_room(session: src.db.SessionDep, response: Response, room_id: int, body: JoinRoomBody) -> Status:
    """Checks the password of room_id and sets the access cookie of that room (httpOnly).

    A wrong password gives 403. A room with no password needs no cookie, so each password is ok.
    """
    password_hash = room_or_404(session, room_id).password_hash
    session.close()  # gives the connection back before the slow check
    if password_hash is None:
        return Status()
    if not verify_password(body.password, password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong room password")
    grant_access(response, room_id, password_hash)
    return Status()


def stream_end(room_id: int, access: RoomAccess) -> str | None:
    """Type of the event that ends an open stream of room_id, or None if the stream can continue."""
    with src.db.Session(src.db.engine) as session:
        room = session.get(Room, room_id)
    if room is None:
        return "missing"
    return None if access.still_valid(room) else "locked"


@router.get("/{room_id}/events", response_class=EventSourceResponse, responses=errors(403))
async def stream_room_events(room_id: int, access: RoomAccessDep) -> AsyncIterable[ServerSentEvent]:
    """Streams the changes of room_id (server-sent events), which holds the one queue of that room.

    Each event has `event` set to its topic and a JSON `data` with `topic`, `type`, and for queue events an `entry_id`.
    - room: `edited`, `deleted`, `missing` (room_id does not exist, and the stream ends), or `locked` (see below).
    - queue, for a request: `downloading` (a guest requested a song), then `queued` (the song is in the order),
      `requested` (the host must accept it) or `rejected` (GET queue gives the reason to the guest who requested it, and
      to the host if the host can accept it).
      `queued` also comes when a guest requests a song from the history. A request for a song that is already in the
      queue sends `voted`.
    - queue, other: `accepted` (the host accepted a requested or rejected entry, which is now the last one in the order),
      `ordered`, `playing`, `paused`, `stopped` (the last track ended, with its `entry_id`), `deleted`, `voted` (with `weight`), `unvoted`, `banned` and `unbanned` (with `song_id`).
    A comment `ping` is sent every 30 seconds to keep the connection open.

    A caller with no access to the room gets 403. When the host sets another password, the stream of each guest sends
    `locked` after `edited` and ends. EventSource then connects again, and gets 403 until the guest joins with the new
    password. The stream of the host continues. The expiry of a cookie does not end an open stream.
    """
    if access is None:
        yield ServerSentEvent(data={"topic": "room", "type": "missing"}, event="room")
        return

    queue = events.subscribe(room_id)
    try:
        # the password can change between the access check and the subscribe
        end = await run_in_threadpool(stream_end, room_id, access)
        while end is None:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=30)
            except TimeoutError:
                yield ServerSentEvent(comment="ping")
                continue
            yield ServerSentEvent(data=event, event=event["topic"])
            if event["topic"] == "room" and event["type"] == "edited":
                end = await run_in_threadpool(stream_end, room_id, access)
        yield ServerSentEvent(data={"topic": "room", "type": end}, event="room")
    finally:
        events.unsubscribe(room_id, queue)


@router.get("/{room_id}", responses=errors(404))
def get_room(session: src.db.SessionDep, room_id: int) -> RoomPublic:
    """The public fields of room_id."""
    room = session.get(src.models.Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Room not found")
    return room_public(room)
