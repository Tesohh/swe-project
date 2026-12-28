"""The password of a room: the join route and the routes that need access."""

from conftest import Client, User, anonymous


def statuses(caller: Client, room_id: int, entry_id: int) -> dict[str, int]:
    """Status of each protected call. The stream is closed after the headers."""
    vote = f"/api/room/{room_id}/queue/vote/{entry_id}"
    with caller.client.stream("GET", f"/api/room/{room_id}/events") as stream:
        events = stream.status_code
    return {
        "queue": caller.client.get(f"/api/room/{room_id}/queue").status_code,
        "request": caller.request(room_id, 2).status_code,
        "vote": caller.client.put(vote).status_code,
        "unvote": caller.client.delete(vote).status_code,
        "events": events,
    }


def protected_room(host: User, password: str = "secret") -> tuple[int, int]:
    room_id = host.create_room(password=password)
    return room_id, host.request_ok(room_id, 1)["id"]


def test_guest_joins_with_the_password(host, guest):
    room_id, entry_id = protected_room(host)
    assert set(statuses(guest, room_id, entry_id).values()) == {403}

    assert guest.join(room_id, "wrong").status_code == 403
    assert set(statuses(guest, room_id, entry_id).values()) == {403}

    assert guest.join(room_id, "secret").status_code == 200
    assert statuses(guest, room_id, entry_id) == {"queue": 200, "request": 201, "vote": 200, "unvote": 200, "events": 200}


def test_host_needs_no_join(host):
    room_id, entry_id = protected_room(host)
    assert statuses(host, room_id, entry_id) == {"queue": 200, "request": 201, "vote": 200, "unvote": 200, "events": 200}


def test_access_is_for_one_room(host, guest):
    first, _ = protected_room(host)
    second, entry_id = protected_room(host)
    assert guest.join(first, "secret").status_code == 200
    assert set(statuses(guest, second, entry_id).values()) == {403}


def test_password_change_ends_access(host, guest, listen):
    room_id, entry_id = protected_room(host)
    guest.join(room_id, "secret")
    listener = listen(room_id, guest)
    listener.wait_for("voted", lambda: guest.vote(room_id, entry_id))

    assert host.client.put(f"/api/room/edit/{room_id}", json={"password": "new"}).status_code == 200
    assert listener.wait_for("locked") == {"topic": "room", "type": "locked"}
    assert set(statuses(guest, room_id, entry_id).values()) == {403}

    assert guest.join(room_id, "new").status_code == 200
    assert guest.queue(room_id)["pending"][0]["id"] == entry_id


def test_join_missing_room_is_404(guest):
    assert guest.join(999999999, "secret").status_code == 404


def test_long_password_is_not_a_server_error(host, guest):
    room_id, _ = protected_room(host)
    assert guest.join(room_id, "x" * 5000).status_code == 403
    assert host.client.put(f"/api/room/edit/{room_id}", json={"password": "x" * 73}).status_code == 422


def test_join_cookie_flags(host):
    room_id, _ = protected_room(host)
    with anonymous() as client:
        header = client.post(f"/api/room/{room_id}/join", json={"password": "secret"}).headers["set-cookie"].lower()
    assert header.startswith(f"room-access-{room_id}=")
    assert all(flag in header for flag in ("httponly", "secure", "samesite=lax", f"path=/api/room/{room_id}"))
