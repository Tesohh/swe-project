"""Live updates (SSE) through the gateway. Caddy must not buffer them."""

from conftest import anonymous, queued_room


def test_queue_events_arrive(host, guest, listen):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    listener = listen(room_id)

    voted = listener.wait_for("voted", lambda: guest.vote(room_id, entry_id))
    assert voted == {"topic": "queue", "type": "voted", "entry_id": entry_id, "weight": 1}

    host.accept(room_id, entry_id)
    assert listener.wait_for("accepted")["entry_id"] == entry_id

    host.client.put(f"/api/room/{room_id}/queue/next")
    assert listener.wait_for("playing")["entry_id"] == entry_id

    host.client.put(f"/api/room/{room_id}/queue/next")
    assert listener.wait_for("stopped") == {"topic": "queue", "type": "stopped", "entry_id": entry_id}

    host.client.delete(f"/api/room/delete/{room_id}")
    assert listener.wait_for("deleted")["topic"] == "room"


def test_missing_room_sends_missing(listen):
    assert listen(999999999).wait_for("missing") == {"topic": "room", "type": "missing"}


def test_request_events(host, guest, listen):
    room_id = host.create_room()
    first = guest.request_ok(room_id, 2)["id"]
    listener = listen(room_id)
    # each state change comes only one time, so a repeated vote first makes sure that the stream is open
    listener.wait_for("voted", lambda: guest.vote(room_id, first))

    entry_id = guest.request(room_id, 1).json()["entry"]["id"]
    assert listener.wait_for("downloading") == {"topic": "queue", "type": "downloading", "entry_id": entry_id}
    # no tagger result, so the host decides
    assert listener.wait_for("requested") == {"topic": "queue", "type": "requested", "entry_id": entry_id}


def test_toggle_sends_paused(host, guest, listen):
    room_id, ids = queued_room(host, guest, [1])
    host.client.put(f"/api/room/{room_id}/queue/next")
    listener = listen(room_id)
    event = listener.wait_for("paused", lambda: host.client.put(f"/api/room/{room_id}/queue/toggle"))
    assert event == {"topic": "queue", "type": "paused", "entry_id": ids[0]}


def test_move_sends_ordered(host, guest, listen):
    room_id, ids = queued_room(host, guest, [1, 2])
    listener = listen(room_id)
    event = listener.wait_for("ordered", lambda: host.client.put(f"/api/room/{room_id}/queue/move/{ids[1]}", json={"position": 0}))
    assert event == {"topic": "queue", "type": "ordered", "entry_id": ids[1]}


def test_remove_entry_sends_queue_deleted(host, guest, listen):
    room_id, ids = queued_room(host, guest, [1, 2])
    listener = listen(room_id)
    # a remove works only one time, so a repeated vote first makes sure that the stream is open
    listener.wait_for("voted", lambda: guest.vote(room_id, ids[0]))
    assert host.client.delete(f"/api/room/{room_id}/queue/item/{ids[1]}").status_code == 200
    assert listener.wait_for("deleted") == {"topic": "queue", "type": "deleted", "entry_id": ids[1]}


def test_unvote_sends_unvoted(host, guest, listen):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    listener = listen(room_id)
    event = listener.wait_for("unvoted", lambda: guest.client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}"))
    assert event == {"topic": "queue", "type": "unvoted", "entry_id": entry_id}


def test_ban_and_unban_send_song_id(host, listen, download):
    room_id = host.create_room()
    song_id = download(1)["id"]
    listener = listen(room_id)

    event = listener.wait_for("banned", lambda: host.client.put(f"/api/room/{room_id}/queue/ban/{song_id}"))
    assert event == {"topic": "queue", "type": "banned", "song_id": song_id}

    event = listener.wait_for("unbanned", lambda: host.client.delete(f"/api/room/{room_id}/queue/ban/{song_id}"))
    assert event == {"topic": "queue", "type": "unbanned", "song_id": song_id}


def test_no_events_from_other_rooms(host, guest, listen):
    room_a = host.create_room()
    entry_a = guest.request_ok(room_a, 1)["id"]
    room_b = host.create_room()
    listener = listen(room_a)
    listener.wait_for("voted", lambda: guest.vote(room_a, entry_a))
    # events of room_a that are still on the way
    listener.drain()

    entry_b = guest.request_ok(room_b, 2)["id"]
    guest.vote(room_b, entry_b)
    host.accept(room_b, entry_b)
    host.client.put(f"/api/room/{room_b}/queue/next")
    host.client.put(f"/api/room/edit/{room_b}", json={"description": "other"})
    assert listener.drain(2.0) == []


def test_stream_content_type(host):
    room_id = host.create_room()
    with anonymous() as client, client.stream("GET", f"/api/room/{room_id}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
