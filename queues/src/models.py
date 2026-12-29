import datetime

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

# queue states that queue_items.state may hold
QUEUE_STATES = ("downloading", "requested", "queued", "playing", "paused", "played", "rejected")
# states that hold a position in the room order
ORDERED_STATES = ("queued", "playing", "paused")
# states that wait for the download or for the host
PENDING_STATES = ("downloading", "requested")
# states that count for the request limit of a guest
OPEN_STATES = ("downloading", "requested", "queued")
STATE_IN = "(" + ", ".join(f"'{state}'" for state in QUEUE_STATES) + ")"


class Room(SQLModel, table=True):
    __tablename__ = "rooms"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    user_id: int = Field(index=True)  # host user who created the room. The user lives in the auth service
    password_hash: str | None  # if set, the room is "password protected"

    description: str | None  # plain text sent to the Decision model to filter song requests


class QueueItem(SQLModel, table=True):
    """One song request in one room. The order lives in position, dense integers from 0."""

    __tablename__ = "queue_items"
    __table_args__ = (
        UniqueConstraint("room_id", "song_id", name="uq_room_song"),  # one entry per song per room
        UniqueConstraint("room_id", "position", name="uq_room_position"),  # no two entries share a position
        Index(
            "uq_room_playing",
            "room_id",
            postgresql_where=text("state IN ('playing', 'paused')"),
            unique=True,  # at most one entry plays or pauses per room
        ),
        Index("ix_queue_room_order", "room_id", "state", "position"),
        CheckConstraint(f"state IN {STATE_IN}", name="ck_queue_state"),
        CheckConstraint("NOT gate_rejected OR state = 'rejected'", name="ck_queue_gate_rejected"),
    )

    id: int | None = Field(default=None, primary_key=True)
    room_id: int = Field(foreign_key="rooms.id", index=True, ondelete="CASCADE")
    song_id: int = Field(index=True)  # the song lives in the songs service

    state: str = Field(default="queued", index=True)
    position: int | None = None  # only for ORDERED_STATES
    reject_reason: str | None = None  # text for the guest, only for rejected entries
    gate_rejected: bool = False  # the gate rejected the downloaded song, so the host can accept it. False for a failed download

    added_by: str | None = Field(default=None, index=True)  # guest session id of the last requester. It is a secret of that guest
    by_host: bool = False  # the host of the room requested the song, so the decision model does not check it
    played_at: datetime.datetime | None = None


class Vote(SQLModel, table=True):
    """One vote per guest per queue entry."""

    __tablename__ = "votes"
    __table_args__ = (
        UniqueConstraint("queue_item_id", "guest_id", name="uq_vote_once"),
        CheckConstraint("weight IN (-1, 1)", name="ck_vote_weight"),  # a score of ±1, never higher
    )

    id: int | None = Field(default=None, primary_key=True)
    queue_item_id: int = Field(foreign_key="queue_items.id", index=True, ondelete="CASCADE")
    guest_id: str = Field(index=True)  # guest session id
    weight: int = Field(default=1)  # 1 or -1, so a guest can downvote


class RoomBan(SQLModel, table=True):
    """A song the host banned in one room. A banned song never enters that queue again."""

    __tablename__ = "room_bans"
    __table_args__ = (UniqueConstraint("room_id", "song_id", name="uq_room_ban"),)

    id: int | None = Field(default=None, primary_key=True)
    room_id: int = Field(foreign_key="rooms.id", index=True, ondelete="CASCADE")
    song_id: int = Field(index=True)
