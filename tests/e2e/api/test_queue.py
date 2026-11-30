"""Queue flow across queues, songs and auth: request, accept, play, move, ban."""

from conftest import media_url


def order_ids(queue: dict) -> list[int]:
    return [e["id"] for e in queue["order"]]


def queued_room(host, guest, songs: list[int]) -> tuple[int, list[int]]:
    """Room of host with songs requested by guest and accepted into the order."""
    room_id = host.create_room()
    ids = [host.accept(room_id, guest.request_ok(room_id, n)["id"])["id"] for n in songs]
    return room_id, ids


def test_request_shows_song_and_user(host, guest):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)

    assert entry["state"] == "requested"
    assert entry["position"] is None
    assert entry["score"] == 1
    assert entry["my_vote"] == 1
    # song data comes from the songs service
    assert entry["song"]["source_url"] == media_url(1)
    assert entry["song"]["title"] == "tone-1"
    # a guest has no account: the queues service gives it a session cookie
    assert guest.guest_id
    assert entry["added_by"] == guest.guest_id

    queue = host.queue(room_id)
    assert [e["id"] for e in queue["pending"]] == [entry["id"]]
    assert queue["order"] == []


def test_same_song_twice_gives_same_entry(host, guest):
    room_id = host.create_room()
    assert guest.request_ok(room_id, 1)["id"] == host.request_ok(room_id, 1)["id"]


def test_request_in_missing_room_is_404(guest):
    assert guest.request(999999999, 1).status_code == 404


def test_accept_puts_entries_in_order(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    queue = host.queue(room_id)
    assert order_ids(queue) == ids
    assert [e["position"] for e in queue["order"]] == [0, 1, 2]
    assert {e["state"] for e in queue["order"]} == {"queued"}
    assert queue["pending"] == []


def test_host_only_actions(host, guest, make_user):
    room_id, ids = queued_room(host, guest, [1])
    other = make_user()
    for method, path in [
        ("PUT", f"/api/room/{room_id}/queue/temp_accept/{ids[0]}"),
        ("PUT", f"/api/room/{room_id}/queue/next"),
        ("PUT", f"/api/room/{room_id}/queue/toggle"),
        ("PUT", f"/api/room/{room_id}/queue/ban/1"),
        ("DELETE", f"/api/room/{room_id}/queue/item/{ids[0]}"),
    ]:
        # a guest has no login, another user is not the host
        assert guest.client.request(method, path).status_code == 403, path
        assert other.client.request(method, path).status_code == 403, path


def test_player_next_toggle_prev(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])

    playing = host.client.put(f"/api/room/{room_id}/queue/next").json()["entry"]
    assert (playing["id"], playing["state"], playing["position"]) == (ids[0], "playing", 0)

    assert host.client.put(f"/api/room/{room_id}/queue/toggle").json()["entry"]["state"] == "paused"
    assert host.client.put(f"/api/room/{room_id}/queue/toggle").json()["entry"]["state"] == "playing"

    assert host.client.put(f"/api/room/{room_id}/queue/next").json()["entry"]["id"] == ids[1]
    queue = host.queue(room_id)
    assert order_ids(queue) == ids[1:]
    assert [e["id"] for e in queue["history"]] == [ids[0]]

    assert host.client.put(f"/api/room/{room_id}/queue/prev").json()["entry"]["id"] == ids[0]
    assert order_ids(host.queue(room_id))[0] == ids[0]


def test_next_at_end_is_409(host, guest):
    room_id, _ = queued_room(host, guest, [1])
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 200
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 409


def test_toggle_with_nothing_playing_is_409(host):
    room_id = host.create_room()
    assert host.client.put(f"/api/room/{room_id}/queue/toggle").status_code == 409


def test_move(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    response = host.client.put(f"/api/room/{room_id}/queue/move/{ids[2]}", json={"position": 0})
    assert response.status_code == 200, response.text
    assert order_ids(host.queue(room_id)) == [ids[2], ids[0], ids[1]]


def test_remove_entry(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    assert host.client.delete(f"/api/room/{room_id}/queue/item/{ids[1]}").status_code == 200
    queue = host.queue(room_id)
    assert order_ids(queue) == [ids[0], ids[2]]
    assert [e["position"] for e in queue["order"]] == [0, 1]


def test_ban_and_unban(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    song_id = host.queue(room_id)["order"][0]["song_id"]

    assert host.client.put(f"/api/room/{room_id}/queue/ban/{song_id}").status_code == 200
    queue = host.queue(room_id)
    assert queue["banned"] == [song_id]
    assert order_ids(queue) == [ids[1]]
    assert guest.request(room_id, 1).status_code == 409

    assert host.client.delete(f"/api/room/{room_id}/queue/ban/{song_id}").status_code == 200
    assert host.queue(room_id)["banned"] == []
    assert guest.request(room_id, 1).status_code == 201


def test_rooms_have_separate_queues(host, guest):
    room_a, ids_a = queued_room(host, guest, [1])
    room_b = host.create_room()
    assert host.queue(room_b)["order"] == []
    assert order_ids(host.queue(room_a)) == ids_a
