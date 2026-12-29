"""Response models of the queues service."""

from common.schemas import SongPayload, Status
from pydantic import BaseModel


class EntryPayload(BaseModel):
    """A queue entry as a client sees it, with the song and the vote score."""

    id: int | None
    song_id: int
    state: str  # downloading, requested, queued, playing, paused, played or rejected
    position: int | None  # only for queued, playing and paused entries
    added_by: str | None  # guest session id of the caller if the caller requested the song, else null
    reject_reason: str | None  # why the song was rejected, only for rejected entries
    can_accept: bool  # True if temp_accept works for this entry: it is requested, or the gate rejected it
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
    pending: list[EntryPayload]  # downloading, or requested (waits for the host)
    rejected: list[EntryPayload]  # newest first. A guest gets only their own requests, maximum 10
    # the host also gets the entries of all guests with can_accept, maximum 50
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
