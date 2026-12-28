"""Access to a room with a password. The join route gives a guest a signed cookie for one room."""

import datetime
import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Annotated

from common.auth import TOKEN_COOKIE, claims_for_audience, create_access_token, user_id_from_token
from fastapi import Depends, HTTPException, Request, Response, status
from sqlmodel import Session

import src.db
from src.models import Room

ACCESS_MAX_AGE = 60 * 60 * 12
ACCESS_AUDIENCE = "room-access"


@dataclass(frozen=True)
class RoomAccess:
    """Why the caller can use a room: as the host, or with this password hash (None is an open room)."""

    is_host: bool
    password_hash: str | None

    def still_valid(self, room: Room) -> bool:
        """False if the room got another password after the access check. The host always keeps access."""
        return self.is_host or room.password_hash is None or room.password_hash == self.password_hash


def access_cookie(room_id: int) -> str:
    return f"room-access-{room_id}"


def _fingerprint(room_id: int, password_hash: str) -> str:
    """Names the current password in a token. The server secret is the key, so the value does not help to guess the password."""
    message = f"{ACCESS_AUDIENCE}:{room_id}:{password_hash}".encode()
    return hmac.new(os.environ["JWT_SECRET_KEY"].encode(), message, hashlib.sha256).hexdigest()


def grant_access(response: Response, room_id: int, password_hash: str) -> None:
    """Sets the access cookie of room_id. It is valid until it expires or the password changes."""
    token = create_access_token(
        {"aud": ACCESS_AUDIENCE, "room": room_id, "pwd": _fingerprint(room_id, password_hash)},
        expires_delta=datetime.timedelta(seconds=ACCESS_MAX_AGE),
    )
    response.set_cookie(
        access_cookie(room_id), token, max_age=ACCESS_MAX_AGE, httponly=True, secure=True, samesite="lax", path=f"/api/room/{room_id}"
    )


def _is_host(request: Request, room: Room) -> bool:
    """True if the auth cookie is valid and names the host. A bad cookie only means that the caller is not the host."""
    token = request.cookies.get(TOKEN_COOKIE)
    if not token:
        return False
    try:
        return user_id_from_token(token) == room.user_id
    except HTTPException:
        return False


def _has_cookie(request: Request, room_id: int, password_hash: str) -> bool:
    claims = claims_for_audience(request.cookies.get(access_cookie(room_id), ""), ACCESS_AUDIENCE)
    if claims is None or claims.get("room") != room_id:
        return False
    return hmac.compare_digest(str(claims.get("pwd")).encode(), _fingerprint(room_id, password_hash).encode())


def check_room_access(request: Request, room_id: int) -> RoomAccess | None:
    """Access of the caller to room_id, or 403. None if the room does not exist, so each route gives its own answer."""
    # own short session: SessionDep stays open until the response ends, and an event stream would keep a connection
    with Session(src.db.engine) as session:
        room = session.get(Room, room_id)
    if room is None:
        return None
    is_host = _is_host(request, room)
    if not is_host and room.password_hash is not None and not _has_cookie(request, room_id, room.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This room needs a password")
    return RoomAccess(is_host=is_host, password_hash=room.password_hash)


NeedsRoomAccess = Depends(check_room_access)
RoomAccessDep = Annotated[RoomAccess | None, NeedsRoomAccess]
