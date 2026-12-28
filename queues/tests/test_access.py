"""The password check of a room: the join route, the access cookie, and the routes that need it."""

import asyncio
import datetime

import pytest
from common.auth import TOKEN_COOKIE, create_access_token
from fastapi.testclient import TestClient
from jose import jwt

import src.main
import src.room.router
from src.access import ACCESS_AUDIENCE, ACCESS_MAX_AGE, RoomAccess, _fingerprint, access_cookie
from src.events import events
from src.models import Room
from src.room.router import stream_room_events
from tests.conftest import GUEST, HOST, song_url, token_for
from tests.helpers import add_requested, create_room, host_put

PASSWORD = "sea-shell"


@pytest.fixture
def guest() -> TestClient:
    """A browser with no account. The cookie path starts with /api, so the tests of the cookie use that prefix."""
    return TestClient(src.main.app, base_url="https://testserver", raise_server_exceptions=False)


def join(client: TestClient, room_id: int, password: str = PASSWORD):
    return client.post(f"/api/room/{room_id}/join", json={"password": password})


def read_queue(client: TestClient, room_id: int) -> int:
    return client.get(f"/api/room/{room_id}/queue").status_code


def set_access(client: TestClient, room_id: int, token: str) -> None:
    client.cookies.set(access_cookie(room_id), token)


def protected_calls(room_id: int, item_id: int) -> list[tuple[str, str, dict]]:
    base = f"/api/room/{room_id}/queue"
    return [
        ("GET", base, {}),
        ("POST", f"{base}/request", {"json": {"query": song_url(2)}}),
        ("PUT", f"{base}/vote/{item_id}", {}),
        ("DELETE", f"{base}/vote/{item_id}", {}),
    ]


def test_protected_routes_need_access(client, guest, services, published):
    room_id = create_room(client)
    item_id = add_requested(client, room_id, 1, user=HOST)
    host_put(client, f"/room/edit/{room_id}", json={"password": PASSWORD})
    published.clear()
    calls = [*protected_calls(room_id, item_id), ("GET", f"/api/room/{room_id}/events", {})]

    for method, path, kwargs in calls:
        response = guest.request(method, path, **kwargs)
        assert response.status_code == 403, path
        assert response.json() == {"detail": "This room needs a password"}
    assert published == []

    assert join(guest, room_id).status_code == 200
    for method, path, kwargs in protected_calls(room_id, item_id):
        assert guest.request(method, path, **kwargs).is_success, path


def test_open_room_needs_no_access(client, guest, services):
    room_id = create_room(client)
    item_id = add_requested(client, room_id, 1, user=HOST)
    for method, path, kwargs in protected_calls(room_id, item_id):
        assert guest.request(method, path, **kwargs).is_success, path


def test_missing_room_is_404(guest):
    for method, path, kwargs in protected_calls(999, 1):
        assert guest.request(method, path, **kwargs).status_code == 404, path
    assert join(guest, 999).status_code == 404


def test_room_info_stays_public(client, guest):
    room_id = create_room(client, password=PASSWORD)
    response = guest.get(f"/api/room/{room_id}")
    assert response.status_code == 200
    assert response.json()["is_password_protected"] is True


def test_host_needs_no_join(client, services):
    room_id = create_room(client, password=PASSWORD)
    assert read_queue(client, room_id) == 200


def test_other_user_is_403(client, guest, services):
    room_id = create_room(client, password=PASSWORD)
    guest.cookies.set(TOKEN_COOKIE, token_for(GUEST))
    assert read_queue(guest, room_id) == 403


@pytest.mark.parametrize(
    "bad",
    ["garbage", create_access_token({"sub": str(HOST)}, datetime.timedelta(seconds=-1))],
    ids=["garbage", "expired"],
)
def test_bad_auth_cookie(client, guest, services, bad):
    room_id = create_room(client, password=PASSWORD)
    guest.cookies.set(TOKEN_COOKIE, bad)
    assert read_queue(guest, room_id) == 403
    assert join(guest, room_id).status_code == 200
    assert read_queue(guest, room_id) == 200


def test_join_cookie_flags(client, guest):
    room_id = create_room(client, password=PASSWORD)
    header = join(guest, room_id).headers["set-cookie"]
    assert header.startswith(f"{access_cookie(room_id)}=")
    flags = {part.strip().lower() for part in header.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", f"max-age={ACCESS_MAX_AGE}", f"path=/api/room/{room_id}"} <= flags


def test_token_does_not_hold_the_hash(client, guest, session):
    room_id = create_room(client, password=PASSWORD)
    join(guest, room_id)
    claims = jwt.get_unverified_claims(guest.cookies[access_cookie(room_id)])
    assert set(claims) == {"aud", "room", "pwd", "exp"}
    assert session.get(Room, room_id).password_hash not in str(claims)


# the last two passwords are over the size limit of passlib, and not valid for bcrypt
@pytest.mark.parametrize("password", ["", "wrong", "x" * 100, "x" * 5000, "a\0b"], ids=["empty", "wrong", "100", "5000", "nul"])
def test_wrong_password_is_403(client, guest, password):
    room_id = create_room(client, password=PASSWORD)
    response = join(guest, room_id, password)
    assert response.status_code == 403
    assert response.json() == {"detail": "Wrong room password"}
    assert "set-cookie" not in response.headers


def test_join_without_password_is_422(client, guest):
    room_id = create_room(client, password=PASSWORD)
    assert guest.post(f"/api/room/{room_id}/join", json={}).status_code == 422


def test_join_open_room_sets_no_cookie(client, guest):
    room_id = create_room(client)
    response = join(guest, room_id, "any")
    assert response.status_code == 200
    assert "set-cookie" not in response.headers


def test_password_of_72_bytes_works(client, guest):
    password = "\u00e9" * 36
    room_id = create_room(client, password=password)
    assert join(guest, room_id, password).status_code == 200


@pytest.mark.parametrize("password", ["x" * 73, "\u00e9" * 37, "x" * 5000, "a\0b"], ids=["73", "74 bytes", "5000", "nul"])
def test_new_password_that_bcrypt_cannot_use_is_422(client, session, password):
    room_id = create_room(client, password=PASSWORD)
    old_hash = session.get(Room, room_id).password_hash
    assert client.post("/room/create", json={"name": "new", "password": password}).status_code == 422
    response = host_put(client, f"/room/edit/{room_id}", json={"password": password})
    assert response.status_code == 422
    assert "72 bytes" in response.json()["detail"]
    session.expire_all()
    assert session.get(Room, room_id).password_hash == old_hash


@pytest.mark.parametrize("new", ["other", PASSWORD], ids=["other", "same text"])
def test_password_change_ends_access(client, guest, services, new):
    room_id = create_room(client, password=PASSWORD)
    join(guest, room_id)
    host_put(client, f"/room/edit/{room_id}", json={"password": new})
    assert read_queue(guest, room_id) == 403
    assert join(guest, room_id, new).status_code == 200
    assert read_queue(guest, room_id) == 200


def test_other_edit_keeps_access(client, guest, services):
    room_id = create_room(client, password=PASSWORD)
    join(guest, room_id)
    host_put(client, f"/room/edit/{room_id}", json={"name": "bar", "description": "d"})
    assert read_queue(guest, room_id) == 200


def test_removed_password_opens_the_room(client, guest, services):
    room_id = create_room(client, password=PASSWORD)
    host_put(client, f"/room/edit/{room_id}", json={"password": ""})
    assert read_queue(guest, room_id) == 200


def test_access_is_for_one_room(client, guest, services):
    first = create_room(client, "a", password=PASSWORD)
    second = create_room(client, "b", password=PASSWORD)
    join(guest, first)
    set_access(guest, second, guest.cookies[access_cookie(first)])
    assert read_queue(guest, first) == 200
    assert read_queue(guest, second) == 403


def test_guest_can_join_two_rooms(client, guest, services):
    rooms = [create_room(client, name, password=PASSWORD) for name in ("a", "b")]
    for room_id in rooms:
        join(guest, room_id)
    assert [read_queue(guest, room_id) for room_id in rooms] == [200, 200]


def access_token(session, room_id: int, seconds: int = 60, **changes) -> str:
    claims = {"aud": ACCESS_AUDIENCE, "room": room_id, "pwd": _fingerprint(room_id, session.get(Room, room_id).password_hash)}
    return create_access_token(claims | changes, datetime.timedelta(seconds=seconds))


def test_valid_token_control(client, guest, session, services):
    room_id = create_room(client, password=PASSWORD)
    set_access(guest, room_id, access_token(session, room_id))
    assert read_queue(guest, room_id) == 200


@pytest.mark.parametrize(
    "changes",
    [{"seconds": -1}, {"aud": "other"}, {"room": 0}, {"pwd": "0" * 64}, {"pwd": None}, {"pwd": "\u00e9"}],
    ids=["expired", "audience", "room", "fingerprint", "null", "not ascii"],
)
def test_bad_access_token_is_403(client, guest, session, services, changes):
    room_id = create_room(client, password=PASSWORD)
    set_access(guest, room_id, access_token(session, room_id, **changes))
    assert read_queue(guest, room_id) == 403


@pytest.mark.parametrize("token", ["", "garbage", token_for(HOST)], ids=["empty", "garbage", "auth token"])
def test_other_value_is_not_room_access(client, guest, services, token):
    room_id = create_room(client, password=PASSWORD)
    set_access(guest, room_id, token)
    assert read_queue(guest, room_id) == 403


def test_room_token_is_not_an_auth_token(client, guest, session):
    room_id = create_room(client, password=PASSWORD)
    # a sub claim must not help
    for token in (access_token(session, room_id), access_token(session, room_id, sub=str(HOST))):
        guest.cookies.set(TOKEN_COOKIE, token)
        assert guest.get("/api/room/mine").status_code == 401
        assert read_queue(guest, room_id) == 403


# --- live events ---


def stream_until_end(room_id: int, access: RoomAccess, action) -> list[str]:
    """Types of the events that an open stream sends after action, until it ends or stays silent."""

    async def run() -> list[str]:
        types: list[str] = []

        async def read() -> None:
            async for sent in stream_room_events(room_id, access):
                types.append(sent.data["type"])
            types.append("end")

        task = asyncio.create_task(read())
        while not events._subs.get(room_id) and not task.done():
            await asyncio.sleep(0.01)
        await asyncio.to_thread(action)
        await asyncio.wait([task], timeout=0.5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return types

    return asyncio.run(run())


@pytest.fixture
def room_and_hash(client, session, monkeypatch) -> tuple[int, str]:
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client, password=PASSWORD)
    return room_id, session.get(Room, room_id).password_hash


def test_password_change_ends_guest_stream(client, room_and_hash):
    room_id, password_hash = room_and_hash
    access = RoomAccess(is_host=False, password_hash=password_hash)
    types = stream_until_end(room_id, access, lambda: host_put(client, f"/room/edit/{room_id}", json={"password": "new"}))
    assert types == ["edited", "locked", "end"]
    assert not events._subs[room_id]


def test_first_password_ends_guest_stream(client, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client)
    access = RoomAccess(is_host=False, password_hash=None)
    types = stream_until_end(room_id, access, lambda: host_put(client, f"/room/edit/{room_id}", json={"password": "new"}))
    assert types == ["edited", "locked", "end"]


@pytest.mark.parametrize(("is_host", "body"), [(True, {"password": "new"}), (False, {"description": "d"}), (False, {"password": ""})])
def test_stream_continues(client, room_and_hash, is_host, body):
    room_id, password_hash = room_and_hash
    access = RoomAccess(is_host=is_host, password_hash=password_hash)
    assert stream_until_end(room_id, access, lambda: host_put(client, f"/room/edit/{room_id}", json=body)) == ["edited"]


def test_password_change_before_subscribe_ends_stream(room_and_hash):
    room_id, _ = room_and_hash
    assert stream_until_end(room_id, RoomAccess(is_host=False, password_hash="old"), lambda: None) == ["locked", "end"]


def test_stream_opens_with_the_cookie(client, guest, monkeypatch):
    room_id = create_room(client, password=PASSWORD)
    join(guest, room_id)
    # the stream ends at once, because the test client reads the full response
    monkeypatch.setattr(src.room.router, "stream_end", lambda *_: "locked")
    response = guest.get(f"/api/room/{room_id}/events")
    assert response.status_code == 200
    assert "event: room" in response.text


def test_missing_room_stream_leaves_no_subscriber(guest, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    assert "missing" in guest.get("/api/room/999/events").text
    assert events._subs == {}
