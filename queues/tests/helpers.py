"""Actions and checks that many queue tests share."""

import asyncio

from common.auth import TOKEN_COOKIE
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import src.db
from src.guest import GUEST_COOKIE
from src.models import QueueItem
from src.queue.downloads import downloads
from tests.conftest import GUEST, HOST, new_client, song_url, token_for


def guest_id_of(user_id: int) -> str:
    return f"guest-{user_id}"


def as_user(client: TestClient, user_id: int) -> TestClient:
    """Sets the login cookie (host routes) and the guest session cookie (user routes) of user_id."""
    client.cookies.set(TOKEN_COOKIE, token_for(user_id))
    client.cookies.set(GUEST_COOKIE, guest_id_of(user_id))
    return client


def create_room(client: TestClient, name: str = "beach", host: int = HOST, **body) -> int:
    as_user(client, host)
    response = client.post("/room/create", json={"name": name, **body})
    assert response.status_code == 201, response.text
    return response.json()["room_id"]


def request_song(client: TestClient, room_id: int, song_id: int, user: int = GUEST):
    as_user(client, user)
    return client.post(f"/room/{room_id}/queue/request", json={"query": song_url(song_id)})


def settle(client: TestClient) -> None:
    """Waits until no download task runs."""

    async def wait() -> None:
        while downloads._tasks:
            await asyncio.wait(list(downloads._tasks), timeout=20)

    client.portal.call(wait)


def other_client(client: TestClient) -> TestClient:
    """A second browser, on the event loop of client."""
    other = new_client()
    other.portal = client.portal
    return other


def add_requested(client: TestClient, room_id: int, song_id: int, user: int = GUEST) -> int:
    """Requests song_id and waits for its download. The song has no tagger result, so the entry is then requested."""
    response = request_song(client, room_id, song_id, user)
    assert response.status_code == 201, response.text
    settle(client)
    return response.json()["entry"]["id"]


def host_put(client: TestClient, path: str, **kwargs):
    as_user(client, HOST)
    return client.put(path, **kwargs)


def add_queued(client: TestClient, room_id: int, song_id: int, user: int = GUEST) -> int:
    """Requests song_id (with an upvote from user) and accepts it into the order."""
    entry_id = add_requested(client, room_id, song_id, user)
    response = host_put(client, f"/room/{room_id}/queue/temp_accept/{entry_id}")
    assert response.status_code == 200, response.text
    return entry_id


def entries(room_id: int) -> list[QueueItem]:
    with Session(src.db.engine) as session:
        return list(session.exec(select(QueueItem).where(QueueItem.room_id == room_id)).all())


def by_id(room_id: int) -> dict[int, QueueItem]:
    return {entry.id: entry for entry in entries(room_id)}  # type: ignore[misc]


def order(room_id: int) -> list[int]:
    """Ids of queued/playing/paused entries, by position."""
    rows = [e for e in entries(room_id) if e.position is not None]
    return [e.id for e in sorted(rows, key=lambda e: e.position)]  # type: ignore[misc]


def check_invariants(room_id: int) -> None:
    """The rules of the queue order that every action must keep."""
    rows = entries(room_id)
    ordered = [e for e in rows if e.state in ("queued", "playing", "paused")]
    positions = sorted(e.position for e in ordered)  # type: ignore[type-var]
    assert positions == list(range(len(ordered))), f"positions not dense: {[(e.id, e.state, e.position) for e in rows]}"
    assert len([e for e in rows if e.state in ("playing", "paused")]) <= 1
    for e in rows:
        if e not in ordered:
            assert e.position is None, f"entry {e.id} is {e.state} with position {e.position}"
