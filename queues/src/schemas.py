"""Response models of the queues service."""

from common.schemas import SongPayload, Status
from pydantic import BaseModel


class EntryPayload(BaseModel):
    """A queue entry as a client sees it, with the song and the vote score."""

    id: int | None
    song_id: int
    state: str  # requested, queued, playing, paused or played
    position: int | None  # None for requested and played entries
    added_by: str | None  # guest session id of the requester
    played_at: str | None  # ISO 8601
    score: int  # sum of the votes
    my_vote: int | None  # 1, -1, or None if the caller did not vote
    playable: bool  # False when the score is not above 0
    song: SongPayload


class EntryResponse(Status):
    """One entry and the status of the request."""

    entry: EntryPayload


class NextResponse(Status):
    """The entry that started, or null when the player stopped at the end of the queue."""

    entry: EntryPayload | None


class QueueView(BaseModel):
    """The full queue of one room."""

    order: list[EntryPayload]
    pending: list[EntryPayload]
    history: list[EntryPayload]
    banned: list[int]  # ids of the banned songs


class RoomPublic(BaseModel):
    """The fields of a room that a client sees."""

    id: int | None
    name: str
    user_id: int  # the host
    description: str | None
    is_password_protected: bool


class RoomCreated(Status):
    """Id of the room that was created or edited."""

    room_id: int | None


class DeleteUserResult(Status):
    """Count of the rooms that went with a deleted user."""

    rooms_deleted: int
