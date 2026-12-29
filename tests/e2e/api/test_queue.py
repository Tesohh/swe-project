"""Queue flow across queues, songs and auth: request, accept, play, move, ban."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import media_url, order_ids, queued_room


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


def test_request_answers_before_the_download_ends(host, guest):
    room_id = host.create_room()
    response = guest.request(room_id, 1)
    assert response.status_code == 201, response.text
    entry = response.json()["entry"]
    assert (entry["state"], entry["position"], entry["score"]) == ("downloading", None, 1)
    assert guest.wait_downloaded(room_id, entry["id"])["state"] == "requested"


def test_guest_id_is_not_shown_to_others(host, guest):
    room_id = host.create_room()
    guest.request_ok(room_id, 1)
    assert guest.queue(room_id)["pending"][0]["added_by"] == guest.guest_id
    assert host.queue(room_id)["pending"][0]["added_by"] is None


def test_can_accept_tells_what_the_host_can_accept(host, guest):
    # the tagger and the decision model do not run here, so no entry is rejected
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)
    assert entry["can_accept"] is True
    assert host.accept(room_id, entry["id"])["can_accept"] is False
    assert host.queue(room_id)["rejected"] == guest.queue(room_id)["rejected"] == []


def test_same_song_twice_gives_same_entry(host, guest):
    room_id = host.create_room()
    assert guest.request_ok(room_id, 1)["id"] == host.request_ok(room_id, 1)["id"]


def test_guest_has_a_limit_of_open_requests(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    # another url is another song
    path, body = f"/api/room/{room_id}/queue/request", {"query": f"{media_url(1)}?song=4"}

    response = guest.client.post(path, json=body)
    assert response.status_code == 409
    assert "3 open requests" in response.json()["detail"]
    # a vote needs no slot
    assert guest.request(room_id, 1).status_code == 201

    assert host.client.delete(f"/api/room/{room_id}/queue/item/{ids[0]}").status_code == 200
    response = guest.client.post(path, json=body)
    assert response.status_code == 201, response.text


def test_host_has_no_limit_of_open_requests(host):
    room_id, _ = queued_room(host, host, [1, 2, 3])
    response = host.client.post(f"/api/room/{room_id}/queue/request", json={"query": f"{media_url(1)}?song=4"})
    assert response.status_code == 201, response.text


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
    # the song that was left waits directly after the current one
    queue = host.queue(room_id)
    assert order_ids(queue) == ids
    assert queue["history"] == []
    assert host.client.put(f"/api/room/{room_id}/queue/next").json()["entry"]["id"] == ids[1]


def test_next_at_end_stops_the_player(host, guest):
    room_id, ids = queued_room(host, guest, [1])
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 200

    response = host.client.put(f"/api/room/{room_id}/queue/next")
    assert response.status_code == 200, response.text
    assert response.json()["entry"] is None
    queue = host.queue(room_id)
    assert queue["order"] == []
    assert [e["id"] for e in queue["history"]] == ids

    # nothing plays and nothing is playable
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 409


def test_next_skips_entry_with_no_upvote(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    guest.client.delete(f"/api/room/{room_id}/queue/vote/{ids[0]}")

    assert host.client.put(f"/api/room/{room_id}/queue/next").json()["entry"]["id"] == ids[1]
    assert order_ids(host.queue(room_id)) == [ids[1], ids[0]]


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


def test_queue_of_missing_room_is_404(guest):
    assert guest.client.get("/api/room/999999999/queue").status_code == 404


def test_empty_query_is_422(host, guest):
    room_id = host.create_room()
    assert guest.client.post(f"/api/room/{room_id}/queue/request", json={"query": ""}).status_code == 422


# search terms need YouTube, so only the unit tests of songs test them
def test_url_with_no_scheme_keeps_the_songs_error(host, guest):
    room_id = host.create_room()
    response = guest.client.post(f"/api/room/{room_id}/queue/request", json={"query": "youtube.com/watch?v=x"})
    assert response.status_code == 422
    # the queues service passes on the 422 and the detail of the songs service
    assert response.json()["detail"] == "A song url must start with http:// or https://"


def test_too_long_query_is_422(host, guest):
    room_id = host.create_room()
    assert guest.client.post(f"/api/room/{room_id}/queue/request", json={"query": "x" * 501}).status_code == 422


def test_other_host_is_422(host, guest):
    room_id = host.create_room()
    response = guest.client.post(f"/api/room/{room_id}/queue/request", json={"query": "http://caddy/tone-1.mp3"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Only YouTube urls are accepted"


def test_parallel_requests_make_one_entry(host, make_guest):
    room_id = host.create_room()
    guests = [make_guest() for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(lambda guest: guest.request(room_id, 3), guests))
    assert [response.status_code for response in responses] == [201] * 4
    assert len({response.json()["entry"]["id"] for response in responses}) == 1
    assert guests[0].queue(room_id)["pending"][0]["score"] == 4


def test_missing_source_is_400(host, guest):
    room_id = host.create_room()
    response = guest.client.post(f"/api/room/{room_id}/queue/request", json={"query": "http://media/missing.mp3"})
    assert response.status_code == 400
    assert host.queue(room_id)["pending"] == []


def test_request_of_played_song_puts_it_back(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    host.client.put(f"/api/room/{room_id}/queue/next")
    host.client.put(f"/api/room/{room_id}/queue/next")
    assert [e["id"] for e in host.queue(room_id)["history"]] == [ids[0]]

    entry = guest.request_ok(room_id, 1)
    assert (entry["id"], entry["state"], entry["position"]) == (ids[0], "queued", 1)
    queue = host.queue(room_id)
    assert order_ids(queue) == [ids[1], ids[0]]
    assert queue["history"] == []


def test_accept_twice_is_409(host, guest):
    room_id, ids = queued_room(host, guest, [1])
    assert host.client.put(f"/api/room/{room_id}/queue/temp_accept/{ids[0]}").status_code == 409


HOST_ROUTES = [
    ("PUT", "/api/room/{room}/queue/temp_accept/{entry}", None),
    ("PUT", "/api/room/{room}/queue/move/{entry}", {"position": 0}),
    ("DELETE", "/api/room/{room}/queue/item/{entry}", None),
    ("PUT", "/api/room/{room}/queue/next", None),
    ("PUT", "/api/room/{room}/queue/prev", None),
    ("PUT", "/api/room/{room}/queue/toggle", None),
    ("PUT", "/api/room/{room}/queue/ban/1", None),
    ("DELETE", "/api/room/{room}/queue/ban/1", None),
]


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_route_in_missing_room_is_404(host, method, path, body):
    response = host.client.request(method, path.format(room=999999999, entry=1), json=body)
    assert response.status_code == 404, response.text


@pytest.mark.parametrize(("method", "path", "body"), [route for route in HOST_ROUTES if "{entry}" in route[1]])
def test_host_route_on_missing_entry_is_404(host, method, path, body):
    room_id = host.create_room()
    response = host.client.request(method, path.format(room=room_id, entry=999999999), json=body)
    assert response.status_code == 404, response.text


def test_move_pending_entry_is_409(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    response = host.client.put(f"/api/room/{room_id}/queue/move/{entry_id}", json={"position": 0})
    assert response.status_code == 409


def test_move_to_negative_position_is_422(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    response = host.client.put(f"/api/room/{room_id}/queue/move/{ids[0]}", json={"position": -1})
    assert response.status_code == 422


def test_move_past_end_goes_to_last_place(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    response = host.client.put(f"/api/room/{room_id}/queue/move/{ids[0]}", json={"position": 99})
    assert response.status_code == 200
    assert response.json()["entry"]["position"] == 2
    queue = host.queue(room_id)
    assert order_ids(queue) == [ids[1], ids[2], ids[0]]
    assert [e["position"] for e in queue["order"]] == [0, 1, 2]


def test_move_playing_entry_is_409(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    host.client.put(f"/api/room/{room_id}/queue/next")
    response = host.client.put(f"/api/room/{room_id}/queue/move/{ids[0]}", json={"position": 2})
    assert response.status_code == 409
    assert order_ids(host.queue(room_id))[0] == ids[0]


def test_next_after_move_in_front_of_playing(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    host.client.put(f"/api/room/{room_id}/queue/next")
    host.client.put(f"/api/room/{room_id}/queue/move/{ids[2]}", json={"position": 0})

    response = host.client.put(f"/api/room/{room_id}/queue/next")
    assert response.status_code == 200
    assert response.json()["entry"]["id"] != ids[0]


def test_next_amount_skips_entries(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    playing = host.client.put(f"/api/room/{room_id}/queue/next", params={"amount": 2}).json()["entry"]
    assert playing["id"] == ids[1]

    # the skipped entry never played, so it stays in the order
    queue = host.queue(room_id)
    assert order_ids(queue) == [ids[1], ids[0], ids[2]]
    assert [e["state"] for e in queue["order"]] == ["playing", "queued", "queued"]
    assert queue["history"] == []


def test_next_amount_zero_is_422(host, guest):
    room_id, _ = queued_room(host, guest, [1])
    assert host.client.put(f"/api/room/{room_id}/queue/next", params={"amount": 0}).status_code == 422


def test_prev_with_no_history_is_409(host, guest):
    room_id, _ = queued_room(host, guest, [1])
    host.client.put(f"/api/room/{room_id}/queue/next")
    assert host.client.put(f"/api/room/{room_id}/queue/prev").status_code == 409
    # the failed prev does not stop the track
    assert host.queue(room_id)["order"][0]["state"] == "playing"


def test_prev_amount_two(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2, 3])
    for _ in ids:
        host.client.put(f"/api/room/{room_id}/queue/next")

    playing = host.client.put(f"/api/room/{room_id}/queue/prev", params={"amount": 2}).json()["entry"]
    assert (playing["id"], playing["state"]) == (ids[0], "playing")
    queue = host.queue(room_id)
    assert order_ids(queue) == ids
    assert queue["history"] == []


def test_prev_to_entry_with_no_upvote_is_409(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    host.client.put(f"/api/room/{room_id}/queue/next")
    host.client.put(f"/api/room/{room_id}/queue/next")
    guest.client.delete(f"/api/room/{room_id}/queue/vote/{ids[0]}")

    assert host.client.put(f"/api/room/{room_id}/queue/prev").status_code == 409


def test_paused_state_shows_in_queue(host, guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    host.client.put(f"/api/room/{room_id}/queue/next")
    host.client.put(f"/api/room/{room_id}/queue/toggle")
    queue = guest.queue(room_id)
    assert [(e["id"], e["state"]) for e in queue["order"]] == [(ids[0], "paused"), (ids[1], "queued")]


def test_ban_song_that_was_never_requested(host, guest, download):
    room_id = host.create_room()
    song_id = download(3)["id"]
    assert host.client.put(f"/api/room/{room_id}/queue/ban/{song_id}").status_code == 200
    assert host.queue(room_id)["banned"] == [song_id]
    assert guest.request(room_id, 3).status_code == 409


def test_ban_removes_pending_entries(host, guest):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)
    assert host.client.put(f"/api/room/{room_id}/queue/ban/{entry['song_id']}").status_code == 200
    assert host.queue(room_id)["pending"] == []


def test_unban_of_song_that_is_not_banned(host):
    room_id = host.create_room()
    assert host.client.delete(f"/api/room/{room_id}/queue/ban/1").status_code == 200
    assert host.queue(room_id)["banned"] == []


def test_removed_song_can_be_requested_again(host, guest):
    room_id, ids = queued_room(host, guest, [1])
    host.client.delete(f"/api/room/{room_id}/queue/item/{ids[0]}")

    entry = guest.request_ok(room_id, 1)
    assert entry["id"] != ids[0]
    assert (entry["state"], entry["score"]) == ("requested", 1)
    assert order_ids(host.queue(room_id)) == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/api/room/{room}/queue/vote/{entry}", None),
        ("PUT", "/api/room/{room}/queue/temp_accept/{entry}", None),
        ("PUT", "/api/room/{room}/queue/move/{entry}", {"position": 0}),
        ("DELETE", "/api/room/{room}/queue/item/{entry}", None),
    ],
)
def test_entry_of_other_room_is_404(host, guest, method, path, body):
    room_a = host.create_room()
    entry_id = guest.request_ok(room_a, 1)["id"]
    if "move" in path:
        host.accept(room_a, entry_id)
    room_b = host.create_room()

    response = host.client.request(method, path.format(room=room_b, entry=entry_id), json=body)
    assert response.status_code == 404, response.text
    # the entry in room_a stays the same
    queue = host.queue(room_a)
    assert entry_id in [e["id"] for e in queue["order"] + queue["pending"]]
