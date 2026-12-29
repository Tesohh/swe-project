"""Dense position order for a room queue.

Positions are integers from 0 for the queued, playing and paused entries of one room.
Every write runs in one transaction with a row lock on the room, so two reorders
of the same room never interleave.
"""

import datetime

from common.auth import CurrentUser
from fastapi import HTTPException, status
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session, col, func, or_, select

from src.models import OPEN_STATES, ORDERED_STATES, PENDING_STATES, QueueItem, Room, RoomBan, Vote
from src.queue.gate import DOES_NOT_FIT, Verdict

# temp range for positions during a renumber, so the unique check never sees a duplicate mid-flight
TEMP_OFFSET = 1_000_000

MAX_OPEN_REQUESTS = 3  # per guest in one room, the host has no limit
MAX_REJECTED = 10  # rejected entries that a guest gets
MAX_REJECTED_HOST = 50


def room_or_404(session: Session, room_id: int) -> Room:
    """Room row for room_id, or 404 if the room is missing."""
    room = session.get(Room, room_id)
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room not found")
    return room


def owned_room(session: Session, room_id: int, user: CurrentUser) -> Room:
    """Room row that user hosts, or 403 if user is not the host."""
    room = room_or_404(session, room_id)
    if room.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the host can manage this room")
    return room


def _transaction(session: Session) -> SessionTransaction:
    """Closes the transaction that the dependencies opened, then opens a fresh one."""
    session.commit()
    return session.begin()


def _lock_room(session: Session, room_id: int) -> None:
    """Row lock on the room row, so writes to one room queue run one at a time."""
    session.exec(select(Room).where(Room.id == room_id).with_for_update()).first()


def entry_or_404(session: Session, room_id: int, item_id: int) -> QueueItem:
    """Queue entry item_id of room room_id, or 404 if it is not in that room."""
    entry = session.exec(select(QueueItem).where(QueueItem.id == item_id, QueueItem.room_id == room_id)).first()
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No queue entry {item_id} in room {room_id}")
    return entry


def required_id(value: int | None, kind: str) -> int:
    """Id of a row that the db already stored, or 500 if it carries none."""
    if value is None:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"{kind} has no id")
    return value


def ordered_ids(session: Session, room_id: int) -> list[int]:
    """Ids of the queued, playing and paused entries of room_id, in the current order.

    Entries with a NULL position sort last, which appends a fresh entry at the end.
    """
    # SQLModel sessions do not autoflush, so pending writes must reach the db before the read
    session.flush()
    entries = session.exec(
        select(QueueItem).where(QueueItem.room_id == room_id, col(QueueItem.state).in_(ORDERED_STATES)).order_by(col(QueueItem.position), col(QueueItem.id))
    ).all()
    return [required_id(entry.id, "queue entry") for entry in entries]


def _renumber(session: Session, room_id: int, ids: list[int]) -> None:
    """Writes dense positions for ids, from 0 to len(ids) - 1."""
    session.flush()
    # a temp range first, so the unique check never sees a duplicate mid-flight
    entries = session.exec(select(QueueItem).where(QueueItem.room_id == room_id, col(QueueItem.state).in_(ORDERED_STATES))).all()
    for entry in entries:
        entry.position = TEMP_OFFSET + required_id(entry.id, "queue entry")
        session.add(entry)
    session.flush()

    for position, item_id in enumerate(ids):
        entry = session.get(QueueItem, item_id)
        if entry is not None:
            entry.position = position
            session.add(entry)


def check_request(session: Session, room_id: int, song_id: int, guest_id: str, *, is_host: bool) -> tuple[QueueItem | None, str | None]:
    """The entry of song_id in room_id, and the state that a request gives it, or None if a request only adds a vote.
    409 if the song is banned, or if the request makes one more open entry and guest_id is at the limit.
    """
    refuse_banned(session, room_id, song_id)
    entry = session.exec(select(QueueItem).where(QueueItem.room_id == room_id, QueueItem.song_id == song_id)).first()
    new_state = "downloading" if entry is None else {"rejected": "downloading", "played": "queued"}.get(entry.state)
    if new_state is not None and not is_host:
        _refuse_at_limit(session, room_id, guest_id)
    return entry, new_state


def _refuse_at_limit(session: Session, room_id: int, guest_id: str) -> None:
    """409 if guest_id has MAX_OPEN_REQUESTS open entries in room_id."""
    count = session.scalar(
        select(func.count()).where(QueueItem.room_id == room_id, QueueItem.added_by == guest_id, col(QueueItem.state).in_(OPEN_STATES))
    )
    if (count or 0) >= MAX_OPEN_REQUESTS:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You already have {MAX_OPEN_REQUESTS} open requests in this room, which is the limit. Wait until one of your songs plays",
        )


def request_entry(session: Session, room_id: int, song_id: int, guest_id: str, *, is_host: bool) -> tuple[int, str | None]:
    """Id of the entry for song_id in room_id with an upvote of guest_id, and its new state, or None if the state did not change.
    A new or rejected song becomes downloading. A played song goes back to the end of the order, because it passed the gate before.
    A request of the host for a downloading song also makes the song skip the decision model.
    409 if the song is banned, or if the guest is at the request limit.
    """
    with _transaction(session):
        _lock_room(session, room_id)
        room_or_404(session, room_id)  # the host can delete the room during the metadata call
        entry, new_state = check_request(session, room_id, song_id, guest_id, is_host=is_host)
        if entry is None:
            entry = QueueItem(room_id=room_id, song_id=song_id)
        if new_state is not None:
            entry.state = new_state
            entry.added_by = guest_id
            entry.reject_reason = None
            entry.gate_rejected = False
            entry.by_host = is_host
            session.add(entry)
            _renumber(session, room_id, ordered_ids(session, room_id))
        elif is_host and entry.state == "downloading":
            entry.by_host = True
            session.add(entry)
        session.flush()
        entry_id = required_id(entry.id, "queue entry")
        _write_vote(session, entry_id, guest_id, 1)
        return entry_id, new_state


def downloading_entries(session: Session) -> list[tuple[int, int, int]]:
    """Room id, entry id and song id of all downloading entries, oldest first."""
    rows = session.exec(select(QueueItem).where(QueueItem.state == "downloading").order_by(col(QueueItem.id))).all()
    return [(row.room_id, required_id(row.id, "queue entry"), row.song_id) for row in rows]


def description_to_check(session: Session, room_id: int, item_id: int) -> str | None:
    """The current room description that the song of a downloading entry must fit.

    None if there is nothing to check: the description is blank, the host requested the song, or the entry is gone.
    """
    query = select(Room.description).join(QueueItem, col(QueueItem.room_id) == Room.id)
    description = session.exec(query.where(QueueItem.id == item_id, Room.id == room_id, col(QueueItem.by_host).is_(False))).first()
    return description if description and description.strip() else None


def finish_download(session: Session, room_id: int, item_id: int, verdict: Verdict) -> str | None:
    """Moves a downloading entry to the state of verdict, and gives the new state. A queued entry gets the last place in the order.

    None if the entry is not downloading now: the host removed it, banned the song (which deletes the entry) or deleted the room.
    """
    with _transaction(session):
        _lock_room(session, room_id)
        entry = session.exec(select(QueueItem).where(QueueItem.id == item_id, QueueItem.room_id == room_id)).first()
        if entry is None or entry.state != "downloading":
            return None
        if entry.by_host and verdict.reject_reason == DOES_NOT_FIT:
            verdict = Verdict("queued")  # the host requested the song during the model call
        entry.state = verdict.state
        entry.reject_reason = verdict.reject_reason
        entry.gate_rejected = verdict.by_gate
        session.add(entry)
        _renumber(session, room_id, ordered_ids(session, room_id))
        return verdict.state


def banned(session: Session, room_id: int, song_id: int) -> bool:
    """True when song_id is banned in room_id."""
    return session.exec(select(RoomBan).where(RoomBan.room_id == room_id, RoomBan.song_id == song_id)).first() is not None


def refuse_banned(session: Session, room_id: int, song_id: int) -> None:
    """409 if song_id is banned in room_id."""
    if banned(session, room_id, song_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Song is banned in this room")


def ban(session: Session, room_id: int, song_id: int) -> None:
    """Blocks song_id in room_id and drops every entry of that song from the queue."""
    with _transaction(session):
        _lock_room(session, room_id)
        if not banned(session, room_id, song_id):
            session.add(RoomBan(room_id=room_id, song_id=song_id))
        entries = session.exec(select(QueueItem).where(QueueItem.room_id == room_id, QueueItem.song_id == song_id)).all()
        for entry in entries:
            session.delete(entry)
        _renumber(session, room_id, ordered_ids(session, room_id))


def unban(session: Session, room_id: int, song_id: int) -> None:
    """Lifts the ban of song_id in room_id. Nothing happens when the song is not banned."""
    with _transaction(session):
        _lock_room(session, room_id)
        row = session.exec(select(RoomBan).where(RoomBan.room_id == room_id, RoomBan.song_id == song_id)).first()
        if row is not None:
            session.delete(row)


def current_entry(session: Session, room_id: int) -> QueueItem | None:
    """The entry that plays or pauses in room_id."""
    return session.exec(
        select(QueueItem).where(
            QueueItem.room_id == room_id,
            col(QueueItem.state).in_(("playing", "paused")),
        )
    ).first()


def score_of(session: Session, entry_id: int) -> int:
    """Net vote score of one entry, counted from its rows."""
    total = session.scalar(select(func.sum(Vote.weight)).where(Vote.queue_item_id == entry_id))
    return int(total or 0)


def _finish(session: Session, current: QueueItem) -> None:
    """Moves current to played history and drops its position."""
    current.state = "played"
    current.position = None
    session.add(current)
    # the player slot must be free in the db before the next entry takes it
    session.flush()


def move(session: Session, room_id: int, item_id: int, position: int) -> QueueItem:
    """Moves entry item_id to position and renumbers the rest of the order."""
    with _transaction(session):
        _lock_room(session, room_id)
        entry = entry_or_404(session, room_id, item_id)
        entry_id = required_id(entry.id, "queue entry")
        ids = ordered_ids(session, room_id)
        if entry_id not in ids:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Entry {item_id} is {entry.state}, not in the order")

        current = current_entry(session, room_id)
        if current is not None and current.id == entry_id:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Entry {item_id} plays, it keeps the first slot")

        first_slot = 1 if current is not None else 0
        index = max(first_slot, min(position, len(ids) - 1))
        ids.remove(entry_id)
        ids.insert(index, entry_id)
        _renumber(session, room_id, ids)
        session.flush()
        session.refresh(entry)
        return entry


def can_accept(entry: QueueItem) -> bool:
    """True if the host can accept entry. A failed download has no audio file, so it cannot be accepted."""
    return entry.state == "requested" or entry.gate_rejected


def accept_entry(session: Session, room_id: int, item_id: int) -> QueueItem:
    """Moves a requested entry, or an entry that the gate rejected, to queued at the end of the order. 409 for each other entry.

    The request limit of the guest does not apply.
    """
    with _transaction(session):
        _lock_room(session, room_id)
        entry = entry_or_404(session, room_id, item_id)
        if not can_accept(entry):
            detail = "is rejected with no audio file. Request the song again" if entry.state == "rejected" else f"is {entry.state}"
            raise HTTPException(status.HTTP_409_CONFLICT, f"Entry {item_id} {detail}")

        entry.state = "queued"
        entry.reject_reason = None
        entry.gate_rejected = False
        entry.position = None
        session.add(entry)
        _renumber(session, room_id, ordered_ids(session, room_id))
        session.flush()
        session.refresh(entry)
        return entry


def toggle_player(session: Session, room_id: int) -> QueueItem:
    """Flips the entry that plays between playing and paused, so it keeps the player slot."""
    with _transaction(session):
        _lock_room(session, room_id)
        current = current_entry(session, room_id)
        if current is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Nothing plays in this room")
        current.state = "paused" if current.state == "playing" else "playing"
        session.add(current)
        session.flush()
        session.refresh(current)
        return current


def play_next(session: Session, room_id: int, amount: int = 1) -> tuple[QueueItem, bool]:
    """Ends the track that plays and starts the playable entry amount places ahead in the order.
    Skipped entries stay in the order, they never played.

    Returns the started entry and False. When no playable entry is ahead of the current track and
    amount is 1, the player stops: returns the ended entry and True.
    """
    with _transaction(session):
        _lock_room(session, room_id)
        current = current_entry(session, room_id)
        ahead = ordered_ids(session, room_id)
        if current is not None:
            ahead.remove(required_id(current.id, "queue entry"))
        scores = vote_counts(session, ahead)
        playable = [entry_id for entry_id in ahead if scores.get(entry_id, 0) > 0]

        if current is not None and not playable and amount == 1:
            _finish(session, current)
            _renumber(session, room_id, ahead)
            session.flush()
            session.refresh(current)
            return current, True

        if amount > len(playable):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {len(playable)} playable entries ahead in this room")

        entry_id = playable[amount - 1]
        if current is not None:
            _finish(session, current)
        ahead.remove(entry_id)
        return _start(session, room_id, entry_id, ahead), False


def _start(session: Session, room_id: int, entry_id: int, rest: list[int]) -> QueueItem:
    """Moves entry entry_id to playing at the first slot, with the entries of rest after it. Callers hold the room lock."""
    entry = session.get(QueueItem, entry_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Queue entry not found")
    entry.state = "playing"
    entry.played_at = datetime.datetime.now(datetime.UTC)
    session.add(entry)
    _renumber(session, room_id, [entry_id, *rest])
    session.flush()
    session.refresh(entry)
    return entry


def play_prev(session: Session, room_id: int, amount: int = 1) -> QueueItem:
    """Starts the track played amount tracks before the current one.
    The current entry and the passed history entries go back to the order after it, in their play order.
    """
    with _transaction(session):
        _lock_room(session, room_id)
        history = session.exec(
            select(QueueItem).where(QueueItem.room_id == room_id, QueueItem.state == "played").order_by(col(QueueItem.played_at).desc())
        ).all()
        if amount > len(history):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {len(history)} tracks played before this one")

        entry_id = required_id(history[amount - 1].id, "queue entry")
        if score_of(session, entry_id) <= 0:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Entry {entry_id} has no upvote, so it stays out of the player",
            )

        passed = list(reversed(history[: amount - 1]))
        # the current entry holds the first slot, so it already follows the passed entries
        rest = [required_id(row.id, "queue entry") for row in passed] + ordered_ids(session, room_id)
        current = current_entry(session, room_id)
        for row in [*passed, current] if current is not None else passed:
            row.state = "queued"
            row.played_at = None
            session.add(row)
        # the player slot must be free in the db before the next entry takes it
        session.flush()
        return _start(session, room_id, entry_id, rest)


def remove_entry(session: Session, room_id: int, item_id: int) -> None:
    """Deletes entry item_id and renumbers the rest of the order."""
    with _transaction(session):
        _lock_room(session, room_id)
        entry = entry_or_404(session, room_id, item_id)
        session.delete(entry)
        _renumber(session, room_id, ordered_ids(session, room_id))


def _write_vote(session: Session, entry_id: int, guest_id: str, weight: int) -> Vote:
    """Adds or changes the vote of guest_id on entry_id. Callers hold the room lock."""
    vote = session.exec(select(Vote).where(Vote.queue_item_id == entry_id, Vote.guest_id == guest_id)).first()
    if vote is None:
        vote = Vote(queue_item_id=entry_id, guest_id=guest_id, weight=weight)
    else:
        vote.weight = weight
    session.add(vote)
    return vote


def set_vote(session: Session, room_id: int, item_id: int, guest_id: str, weight: int) -> Vote:
    """Stores weight as the vote of guest_id on entry item_id. Callers pass 1 or -1 only."""
    with _transaction(session):
        _lock_room(session, room_id)
        entry = entry_or_404(session, room_id, item_id)
        entry_id = required_id(entry.id, "queue entry")
        vote = _write_vote(session, entry_id, guest_id, weight)
        session.flush()
        session.refresh(vote)
        return vote


def clear_vote(session: Session, room_id: int, item_id: int, guest_id: str) -> None:
    """Removes the vote of guest_id on entry item_id."""
    with _transaction(session):
        _lock_room(session, room_id)
        entry = entry_or_404(session, room_id, item_id)
        existing = session.exec(
            select(Vote).where(
                Vote.queue_item_id == required_id(entry.id, "queue entry"),
                Vote.guest_id == guest_id,
            )
        ).first()
        if existing is not None:
            session.delete(existing)


def vote_counts(session: Session, ids: list[int]) -> dict[int, int]:
    """Net vote weight per entry, keyed by entry id."""
    if not ids:
        return {}
    rows = session.exec(select(Vote.queue_item_id, func.sum(Vote.weight)).where(col(Vote.queue_item_id).in_(ids)).group_by(col(Vote.queue_item_id))).all()
    return {int(row[0]): int(row[1] or 0) for row in rows}


def votes_by_guest(session: Session, ids: list[int], guest_id: str) -> dict[int, int]:
    """Vote weight that guest_id holds per entry, keyed by entry id."""
    if not ids:
        return {}
    rows = session.exec(select(Vote.queue_item_id, Vote.weight).where(col(Vote.queue_item_id).in_(ids), col(Vote.guest_id) == guest_id)).all()
    return {int(row[0]): int(row[1]) for row in rows}


def order_of(session: Session, room_id: int) -> list[QueueItem]:
    """Queued, playing and paused entries of room_id, in position order."""
    return list(
        session.exec(
            select(QueueItem).where(QueueItem.room_id == room_id, col(QueueItem.state).in_(ORDERED_STATES)).order_by(col(QueueItem.position), col(QueueItem.id))
        ).all()
    )


def pending_of(session: Session, room_id: int) -> list[QueueItem]:
    """Entries of room_id that wait for their download or for the host, oldest first."""
    return list(
        session.exec(
            select(QueueItem).where(QueueItem.room_id == room_id, col(QueueItem.state).in_(PENDING_STATES)).order_by(col(QueueItem.id))
        ).all()
    )


def rejected_of(session: Session, room_id: int, guest_id: str, *, is_host: bool) -> list[QueueItem]:
    """Rejected entries of room_id that guest_id requested, newest first. The host also gets the entries of all guests that the gate rejected."""
    visible = QueueItem.added_by == guest_id
    if is_host:
        visible = or_(visible, col(QueueItem.gate_rejected))
    return list(
        session.exec(
            select(QueueItem)
            .where(QueueItem.room_id == room_id, QueueItem.state == "rejected", visible)
            .order_by(col(QueueItem.id).desc())
            .limit(MAX_REJECTED_HOST if is_host else MAX_REJECTED)
        ).all()
    )


def history_of(session: Session, room_id: int, limit: int = 10) -> list[QueueItem]:
    """Played entries of room_id, newest first."""
    return list(
        session.exec(
            select(QueueItem).where(QueueItem.room_id == room_id, QueueItem.state == "played").order_by(col(QueueItem.played_at).desc()).limit(limit)
        ).all()
    )
