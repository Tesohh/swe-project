"""Queue order: requests, accept, move, next, prev, toggle, ban, remove.

check_invariants runs after each action, so a broken order fails the test that broke it.
"""

import datetime

import httpx
import pytest
from common.auth import TOKEN_COOKIE
from sqlmodel import col, select

from src.guest import GUEST_COOKIE
from src.models import Room, RoomBan, Vote
from src.queue import order as order_module
from tests.conftest import GUEST, HOST, OTHER, fake_song, song_url
from tests.helpers import (
    add_queued,
    add_requested,
    as_user,
    by_id,
    check_invariants,
    create_room,
    guest_id_of,
    host_put,
    order,
    request_song,
)


@pytest.fixture
def room(client, services) -> int:
    return create_room(client)


def queue_of(client, room_id: int) -> dict:
    as_user(client, GUEST)
    response = client.get(f"/room/{room_id}/queue")
    assert response.status_code == 200, response.text
    return response.json()


def playing(room_id: int):
    return [e for e in by_id(room_id).values() if e.state in ("playing", "paused")]


def snapshot(room_id: int) -> dict:
    return {e.id: (e.state, e.position, e.played_at) for e in by_id(room_id).values()}


def states(room_id: int) -> dict:
    return {e.id: e.state for e in by_id(room_id).values()}


# --- request ---


def test_request_creates_downloading_entry_with_upvote(client, room, published):
    response = request_song(client, room, 1)
    assert response.status_code == 201
    entry = response.json()["entry"]
    assert entry["state"] == "downloading"
    assert entry["reject_reason"] is None
    assert entry["position"] is None
    assert entry["score"] == 1
    assert entry["my_vote"] == 1
    assert entry["playable"] is True
    assert entry["added_by"] == guest_id_of(GUEST)
    assert entry["song"]["id"] == 1
    assert (room, {"topic": "queue", "type": "downloading", "entry_id": entry["id"]}) in published
    check_invariants(room)


def test_request_without_login_sets_guest_cookie(client, room):
    client.cookies.clear()
    response = client.post(f"/room/{room}/queue/request", json={"query": song_url(1)})
    assert response.status_code == 201, response.text
    guest_id = client.cookies.get(GUEST_COOKIE)
    assert guest_id
    assert response.json()["entry"]["added_by"] == guest_id
    assert response.json()["entry"]["my_vote"] == 1


def test_queue_read_without_login(client, room):
    add_requested(client, room, 1)
    client.cookies.clear()
    assert client.get(f"/room/{room}/queue").status_code == 200


def test_request_empty_query_is_422(client, room):
    as_user(client, GUEST)
    assert client.post(f"/room/{room}/queue/request", json={"query": ""}).status_code == 422


def test_request_maximum_query_length(client, room, services):
    as_user(client, GUEST)
    services["lookup"].respond(200, json={"song_id": None})
    services["metadata"].respond(200, json={"song": fake_song(1)})
    codes = [client.post(f"/room/{room}/queue/request", json={"query": "x" * n}).status_code for n in (501, 500)]
    assert codes == [422, 201]
    assert services["metadata"].call_count == 1


def test_search_result_that_is_banned_is_409(client, room, services):
    host_put(client, f"/room/{room}/queue/ban/1")
    as_user(client, GUEST)
    services["lookup"].respond(200, json={"song_id": None})
    services["metadata"].respond(200, json={"song": fake_song(1)})
    assert client.post(f"/room/{room}/queue/request", json={"query": "some song name"}).status_code == 409
    assert by_id(room) == {}


def test_request_unknown_room_is_404(client, services):
    assert request_song(client, 999, 1).status_code == 404


def test_request_same_song_twice_gives_same_entry(client, room):
    first = add_requested(client, room, 1, GUEST)
    second = add_requested(client, room, 1, OTHER)
    assert first == second
    assert len(by_id(room)) == 1
    assert queue_of(client, room)["pending"][0]["score"] == 2


def test_request_banned_song_is_409(client, room):
    host_put(client, f"/room/{room}/queue/ban/1")
    assert request_song(client, room, 1).status_code == 409
    assert by_id(room) == {}


def test_request_banned_song_is_refused_before_the_metadata_call(client, room, services):
    services["lookup"].mock(return_value=httpx.Response(200, json={"song_id": 1}))
    host_put(client, f"/room/{room}/queue/ban/1")
    # another url form of song 1
    response = client.post(f"/room/{room}/queue/request", json={"query": "https://youtu.be/one?si=x"})
    assert (response.status_code, response.json()["detail"]) == (409, "Song is banned in this room")
    assert services["lookup"].calls.last.request.url.params["query"] == "https://youtu.be/one?si=x"
    assert services["metadata"].call_count == 0


def test_song_banned_during_the_metadata_call_is_409(client, room, services, session):
    def ban_then_answer(request):
        order_module.ban(session, room, 1)
        return httpx.Response(200, json={"song": fake_song(1)})

    services["metadata"].mock(side_effect=ban_then_answer)
    assert request_song(client, room, 1).status_code == 409
    assert by_id(room) == {}


def test_room_deleted_during_the_metadata_call_is_404(client, room, services, session):
    def delete_then_answer(request):
        session.delete(session.get(Room, room))
        session.commit()
        return httpx.Response(200, json={"song": fake_song(1)})

    services["metadata"].mock(side_effect=delete_then_answer)
    assert request_song(client, room, 1).status_code == 404


def test_request_again_changes_a_downvote_to_an_upvote(client, room):
    entry = add_requested(client, room, 1)
    client.put(f"/room/{room}/queue/vote/{entry}", params={"direction": "down"})
    add_requested(client, room, 1)
    assert queue_of(client, room)["pending"][0]["score"] == 1


def test_request_played_song_goes_back_to_end_of_order(client, room, services, published):
    a = add_queued(client, room, 1)
    b = add_queued(client, room, 2)
    host_put(client, f"/room/{room}/queue/next")  # a plays
    host_put(client, f"/room/{room}/queue/next")  # a played, b plays
    assert by_id(room)[a].state == "played"

    assert add_requested(client, room, 1, OTHER) == a
    # no gate again, because the song played before
    assert services["download"].call_count == 2
    assert by_id(room)[a].state == "queued"
    assert by_id(room)[a].added_by == guest_id_of(OTHER)
    assert published[-1] == (room, {"topic": "queue", "type": "queued", "entry_id": a})
    assert order(room) == [b, a]
    check_invariants(room)


def test_get_queue_shape(client, room):
    add_queued(client, room, 1)
    add_requested(client, room, 2)
    host_put(client, f"/room/{room}/queue/ban/3")
    body = queue_of(client, room)
    assert set(body) == {"order", "pending", "rejected", "history", "banned"}
    assert [e["song_id"] for e in body["order"]] == [1]
    assert [e["song_id"] for e in body["pending"]] == [2]
    assert body["history"] == []
    assert body["banned"] == [3]


def test_get_queue_unknown_room_is_404(client, services):
    as_user(client, GUEST)
    assert client.get("/room/999/queue").status_code == 404


# --- accept ---


def test_accept_appends_to_order(client, room, published):
    a = add_queued(client, room, 1)
    b = add_requested(client, room, 2)
    response = host_put(client, f"/room/{room}/queue/temp_accept/{b}")
    assert response.status_code == 200
    assert response.json()["entry"]["state"] == "queued"
    assert order(room) == [a, b]
    assert (room, {"topic": "queue", "type": "accepted", "entry_id": b}) in published
    check_invariants(room)


def test_accept_twice_is_409(client, room):
    a = add_queued(client, room, 1)
    assert host_put(client, f"/room/{room}/queue/temp_accept/{a}").status_code == 409


def test_accept_unknown_entry_is_404(client, room):
    assert host_put(client, f"/room/{room}/queue/temp_accept/999").status_code == 404


def test_accept_entry_of_other_room_is_404(client, services):
    room_a = create_room(client, "a")
    room_b = create_room(client, "b")
    entry = add_requested(client, room_a, 1)
    assert host_put(client, f"/room/{room_b}/queue/temp_accept/{entry}").status_code == 404


# --- move ---


@pytest.fixture
def three(client, room) -> list[int]:
    return [add_queued(client, room, song) for song in (1, 2, 3)]


@pytest.mark.parametrize(
    ("index", "position", "expected"),
    [
        (2, 0, [2, 0, 1]),
        (0, 1, [1, 0, 2]),
        (0, 2, [1, 2, 0]),
        (0, 99, [1, 2, 0]),  # past the end clamps to the last slot
        (1, 1, [0, 1, 2]),
    ],
)
def test_move(client, room, three, index, position, expected):
    response = host_put(client, f"/room/{room}/queue/move/{three[index]}", json={"position": position})
    assert response.status_code == 200
    assert order(room) == [three[i] for i in expected]
    check_invariants(room)


def test_move_negative_position_is_422(client, room, three):
    assert host_put(client, f"/room/{room}/queue/move/{three[0]}", json={"position": -1}).status_code == 422


def test_move_requested_entry_is_409(client, room, three):
    pending = add_requested(client, room, 9, OTHER)
    assert host_put(client, f"/room/{room}/queue/move/{pending}", json={"position": 0}).status_code == 409


def test_move_unknown_entry_is_404(client, room, three):
    assert host_put(client, f"/room/{room}/queue/move/999", json={"position": 0}).status_code == 404


# --- next ---


def test_next_starts_first_entry(client, room, three):
    response = host_put(client, f"/room/{room}/queue/next")
    assert response.status_code == 200
    entry = by_id(room)[three[0]]
    assert entry.state == "playing"
    assert entry.position == 0
    assert entry.played_at is not None
    check_invariants(room)


def test_next_moves_current_to_history(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")
    rows = by_id(room)
    assert rows[three[0]].state == "played"
    assert rows[three[1]].state == "playing"
    assert order(room) == [three[1], three[2]]
    history = queue_of(client, room)["history"]
    assert [e["id"] for e in history] == [three[0]]
    check_invariants(room)


def test_next_with_amount_skips_entries(client, room, three):
    host_put(client, f"/room/{room}/queue/next")  # 0 plays
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 2}).status_code == 200
    rows = by_id(room)
    assert rows[three[2]].state == "playing"
    assert rows[three[1]].state == "queued"  # skipped, never played
    assert rows[three[0]].state == "played"
    check_invariants(room)


def test_next_past_end_is_409(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 3}).status_code == 409
    assert by_id(room)[three[0]].state == "playing"


def test_next_on_empty_queue_is_409(client, room):
    assert host_put(client, f"/room/{room}/queue/next").status_code == 409


def test_next_amount_zero_is_422(client, room, three):
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 0}).status_code == 422


def downvote(client, room_id: int, *entry_ids: int) -> None:
    """Turns the upvote of GUEST into a downvote, so the entries are not playable."""
    as_user(client, GUEST)
    for entry_id in entry_ids:
        assert client.put(f"/room/{room_id}/queue/vote/{entry_id}", params={"direction": "down"}).status_code == 200


def test_next_on_entry_without_upvote_is_409(client, room):
    a = add_queued(client, room, 1)
    downvote(client, room, a)
    assert host_put(client, f"/room/{room}/queue/next").status_code == 409
    assert by_id(room)[a].state == "queued"


def test_next_skips_entries_that_are_not_playable(client, room, three):
    downvote(client, room, three[0])
    as_user(client, GUEST)
    client.delete(f"/room/{room}/queue/vote/{three[1]}")  # score 0
    response = host_put(client, f"/room/{room}/queue/next")
    assert response.status_code == 200
    assert response.json()["entry"]["id"] == three[2]
    assert states(room) == {three[0]: "queued", three[1]: "queued", three[2]: "playing"}
    assert order(room) == [three[2], three[0], three[1]]
    check_invariants(room)


def test_next_amount_counts_playable_entries_only(client, room, three):
    d = add_queued(client, room, 4, OTHER)
    host_put(client, f"/room/{room}/queue/next")  # 0 plays
    downvote(client, room, three[1])
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 2}).status_code == 200
    assert by_id(room)[d].state == "playing"
    assert order(room) == [d, three[1], three[2]]
    check_invariants(room)


def test_next_starts_entry_with_lower_id(client, room, three):
    host_put(client, f"/room/{room}/queue/move/{three[2]}", json={"position": 0})
    host_put(client, f"/room/{room}/queue/next")  # 2 plays
    assert host_put(client, f"/room/{room}/queue/next").status_code == 200
    assert states(room) == {three[0]: "playing", three[1]: "queued", three[2]: "played"}
    check_invariants(room)


@pytest.mark.parametrize("pause", [False, True])
def test_next_ends_last_song(client, room, published, pause):
    a = add_queued(client, room, 1)
    host_put(client, f"/room/{room}/queue/next")
    if pause:
        host_put(client, f"/room/{room}/queue/toggle")
    response = host_put(client, f"/room/{room}/queue/next")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "entry": None}
    assert states(room) == {a: "played"}
    assert [e["id"] for e in queue_of(client, room)["history"]] == [a]
    assert published[-1] == (room, {"topic": "queue", "type": "stopped", "entry_id": a})
    check_invariants(room)

    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/next").status_code == 409  # nothing plays now
    assert snapshot(room) == before


def test_next_ends_song_and_keeps_entries_that_are_not_playable(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    downvote(client, room, three[1], three[2])
    assert host_put(client, f"/room/{room}/queue/next").json()["entry"] is None
    assert states(room) == {three[0]: "played", three[1]: "queued", three[2]: "queued"}
    assert order(room) == [three[1], three[2]]
    check_invariants(room)


def test_next_amount_two_on_last_song_is_409(client, room, published):
    add_queued(client, room, 1)
    host_put(client, f"/room/{room}/queue/next")
    before = snapshot(room)
    sent = len(published)
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 2}).status_code == 409
    assert snapshot(room) == before
    assert len(published) == sent


def test_next_amount_past_playable_entries_is_409(client, room, started):
    downvote(client, room, started[1])
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 2}).status_code == 409
    assert snapshot(room) == before


# --- toggle ---


def test_toggle_nothing_playing_is_409(client, room, three):
    assert host_put(client, f"/room/{room}/queue/toggle").status_code == 409


def test_toggle_flips_playing_and_paused(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    response = host_put(client, f"/room/{room}/queue/toggle")
    assert response.json()["entry"]["state"] == "paused"
    check_invariants(room)
    response = host_put(client, f"/room/{room}/queue/toggle")
    assert response.json()["entry"]["state"] == "playing"
    check_invariants(room)


@pytest.fixture
def paused(client, room, three) -> list[int]:
    """three[0] is paused, three[1] and three[2] wait."""
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/toggle")
    assert by_id(room)[three[0]].state == "paused"
    return three


def test_accept_while_paused(client, room, paused):
    entry = add_requested(client, room, 9)
    assert host_put(client, f"/room/{room}/queue/temp_accept/{entry}").status_code == 200
    check_invariants(room)


def test_move_while_paused(client, room, paused):
    assert host_put(client, f"/room/{room}/queue/move/{paused[2]}", json={"position": 1}).status_code == 200
    check_invariants(room)


def test_next_while_paused_plays_next_entry(client, room, paused):
    assert host_put(client, f"/room/{room}/queue/next").status_code == 200
    rows = by_id(room)
    assert rows[paused[0]].state == "played"
    assert rows[paused[1]].state == "playing"
    check_invariants(room)


def test_ban_while_paused(client, room, paused):
    banned_song = by_id(room)[paused[1]].song_id
    assert host_put(client, f"/room/{room}/queue/ban/{banned_song}").status_code == 200
    check_invariants(room)


def test_remove_while_paused(client, room, paused):
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/{paused[1]}").status_code == 200
    check_invariants(room)


# --- prev ---


def test_prev_restores_last_played(client, room, three):
    host_put(client, f"/room/{room}/queue/next")  # 0 plays
    host_put(client, f"/room/{room}/queue/next")  # 0 played, 1 plays
    response = host_put(client, f"/room/{room}/queue/prev")
    assert response.status_code == 200
    rows = by_id(room)
    assert rows[three[0]].state == "playing"
    assert rows[three[1]].state == "queued"
    assert rows[three[1]].played_at is None
    assert order(room) == three
    check_invariants(room)


def test_prev_without_history_is_409(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 409
    assert by_id(room)[three[0]].state == "playing"


def test_prev_amount_past_history_is_409(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/prev", params={"amount": 5}).status_code == 409
    assert snapshot(room) == before


# --- ban / unban / remove ---


def test_ban_removes_entries_and_renumbers(client, room, three, published):
    song = by_id(room)[three[1]].song_id
    assert host_put(client, f"/room/{room}/queue/ban/{song}").status_code == 200
    assert order(room) == [three[0], three[2]]
    assert (room, {"topic": "queue", "type": "banned", "song_id": song}) in published
    check_invariants(room)


def test_ban_twice_is_handled(client, room):
    host_put(client, f"/room/{room}/queue/ban/1")
    assert host_put(client, f"/room/{room}/queue/ban/1").status_code < 500


def test_unban_allows_request_again(client, room):
    host_put(client, f"/room/{room}/queue/ban/1")
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/ban/1").status_code == 200
    assert request_song(client, room, 1).status_code == 201


def test_unban_song_not_banned_is_ok(client, room):
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/ban/1").status_code == 200


def test_remove_entry_renumbers(client, room, three, published):
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/{three[0]}").status_code == 200
    assert order(room) == [three[1], three[2]]
    assert (room, {"topic": "queue", "type": "deleted", "entry_id": three[0]}) in published
    check_invariants(room)


def test_removed_song_can_be_requested_again(client, room, three):
    song = by_id(room)[three[0]].song_id
    as_user(client, HOST)
    client.delete(f"/room/{room}/queue/item/{three[0]}")
    assert request_song(client, room, song).status_code == 201


def test_remove_unknown_entry_is_404(client, room):
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/999").status_code == 404


# --- host only ---


HOST_ROUTES = [
    ("put", "/room/{room}/queue/move/{entry}", {"position": 0}),
    ("put", "/room/{room}/queue/ban/1", None),
    ("delete", "/room/{room}/queue/ban/1", None),
    ("put", "/room/{room}/queue/temp_accept/{entry}", None),
    ("put", "/room/{room}/queue/toggle", None),
    ("put", "/room/{room}/queue/next", None),
    ("put", "/room/{room}/queue/prev", None),
    ("delete", "/room/{room}/queue/item/{entry}", None),
]


def send(client, method: str, path: str, body, room: int, entry: int):
    kwargs = {"json": body} if body is not None else {}
    return client.request(method.upper(), path.format(room=room, entry=entry), **kwargs)


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_routes_refuse_guest(client, room, method, path, body):
    entry = add_requested(client, room, 5)
    before = {e.id: (e.state, e.position) for e in by_id(room).values()}
    as_user(client, GUEST)
    assert send(client, method, path, body, room, entry).status_code == 403
    assert {e.id: (e.state, e.position) for e in by_id(room).values()} == before


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_routes_without_token_is_403(client, room, method, path, body):
    entry = add_requested(client, room, 5)
    before = snapshot(room)
    client.cookies.clear()
    assert send(client, method, path, body, room, entry).status_code == 403
    assert snapshot(room) == before


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_routes_bad_token_is_401(client, room, method, path, body):
    entry = add_requested(client, room, 5)
    before = snapshot(room)
    client.cookies.set(TOKEN_COOKIE, "not-a-token")
    assert send(client, method, path, body, room, entry).status_code == 401
    assert snapshot(room) == before


def add_queued_by(client, room_id: int, song_id: int, host: int) -> int:
    entry = add_requested(client, room_id, song_id)
    as_user(client, host)
    assert client.put(f"/room/{room_id}/queue/temp_accept/{entry}").status_code == 200
    return entry


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_routes_refuse_host_of_other_room(client, services, method, path, body):
    room = create_room(client, "theirs", host=OTHER)
    entry = add_queued_by(client, room, 5, OTHER)
    before = snapshot(room)
    as_user(client, HOST)
    assert send(client, method, path, body, room, entry).status_code == 403
    assert snapshot(room) == before


@pytest.mark.parametrize(("method", "path", "body"), HOST_ROUTES)
def test_host_routes_unknown_room_is_404(client, services, method, path, body):
    as_user(client, HOST)
    assert send(client, method, path, body, 999, 1).status_code == 404


def test_prev_amount_zero_is_422(client, room, three):
    assert host_put(client, f"/room/{room}/queue/prev", params={"amount": 0}).status_code == 422


# --- move with a playing entry ---


@pytest.fixture
def started(client, room, three) -> list[int]:
    """three[0] plays, three[1] and three[2] wait."""
    host_put(client, f"/room/{room}/queue/next")
    assert by_id(room)[three[0]].state == "playing"
    return three


def test_move_in_front_of_playing_then_next(client, room, started):
    a, _, c = started
    assert host_put(client, f"/room/{room}/queue/move/{c}", json={"position": 0}).status_code == 200
    assert host_put(client, f"/room/{room}/queue/next").status_code == 200
    rows = by_id(room)
    assert rows[a].state == "played"
    assert rows[c].state == "playing"
    check_invariants(room)


def test_move_playing_entry_is_409_then_next(client, room, started):
    a, b, _ = started
    assert host_put(client, f"/room/{room}/queue/move/{a}", json={"position": 2}).status_code == 409
    assert host_put(client, f"/room/{room}/queue/next").status_code == 200
    rows = by_id(room)
    assert rows[a].state == "played"
    assert rows[b].state == "playing"
    check_invariants(room)


def test_move_entry_of_other_room_is_404(client, services):
    room_a = create_room(client, "a")
    room_b = create_room(client, "b")
    add_queued(client, room_b, 2)
    entry = add_queued(client, room_a, 1)
    before = snapshot(room_a)
    assert host_put(client, f"/room/{room_b}/queue/move/{entry}", json={"position": 0}).status_code == 404
    assert snapshot(room_a) == before


def test_move_played_entry_is_409(client, room, started):
    host_put(client, f"/room/{room}/queue/next")  # started[0] is played
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/move/{started[0]}", json={"position": 0}).status_code == 409
    assert snapshot(room) == before


# --- next, more cases ---


def test_next_409_keeps_state(client, room, started):
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 3}).status_code == 409
    assert snapshot(room) == before


def test_next_entry_with_score_zero_is_409(client, room):
    a = add_queued(client, room, 1)
    as_user(client, GUEST)
    assert client.delete(f"/room/{room}/queue/vote/{a}").status_code == 200
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/next").status_code == 409
    assert snapshot(room) == before


def test_next_amount_two_with_nothing_playing(client, room, three):
    assert host_put(client, f"/room/{room}/queue/next", params={"amount": 2}).status_code == 200
    rows = by_id(room)
    assert rows[three[1]].state == "playing"
    assert rows[three[0]].state == "queued"
    assert order(room) == [three[1], three[0], three[2]]
    check_invariants(room)


# --- prev, more cases ---


def test_prev_with_nothing_playing(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")  # 0 played, 1 plays
    as_user(client, HOST)
    client.delete(f"/room/{room}/queue/item/{three[1]}")
    assert playing(room) == []
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 200
    assert by_id(room)[three[0]].state == "playing"
    assert order(room) == [three[0], three[2]]
    check_invariants(room)


def test_prev_amount_two(client, room, three):
    for _ in three:
        host_put(client, f"/room/{room}/queue/next")  # 2 plays at the end
    assert host_put(client, f"/room/{room}/queue/prev", params={"amount": 2}).status_code == 200
    assert states(room) == {three[0]: "playing", three[1]: "queued", three[2]: "queued"}
    assert order(room) == three
    check_invariants(room)


def test_prev_target_without_upvote_is_409_and_rolls_back(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")  # 0 played, 1 plays
    as_user(client, GUEST)
    client.put(f"/room/{room}/queue/vote/{three[0]}", params={"direction": "down"})
    before = snapshot(room)
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 409
    assert snapshot(room) == before
    assert by_id(room)[three[1]].state == "playing"


def test_prev_while_paused(client, room, paused):
    host_put(client, f"/room/{room}/queue/next")  # 0 played, 1 plays
    host_put(client, f"/room/{room}/queue/toggle")
    assert by_id(room)[paused[1]].state == "paused"
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 200
    rows = by_id(room)
    assert rows[paused[0]].state == "playing"
    assert rows[paused[1]].state == "queued"
    check_invariants(room)


def test_prev_twice_goes_back_two_songs(client, room, three):
    for _ in three:
        host_put(client, f"/room/{room}/queue/next")  # 2 plays at the end
    host_put(client, f"/room/{room}/queue/prev")
    assert order(room) == [three[1], three[2]]
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 200
    assert states(room) == {three[0]: "playing", three[1]: "queued", three[2]: "queued"}
    assert order(room) == three
    check_invariants(room)


def test_next_after_prev_plays_the_song_that_was_left(client, room, three):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")  # 0 played, 1 plays
    host_put(client, f"/room/{room}/queue/prev")
    assert host_put(client, f"/room/{room}/queue/next").json()["entry"]["id"] == three[1]
    assert states(room) == {three[0]: "played", three[1]: "playing", three[2]: "queued"}
    assert order(room) == [three[1], three[2]]
    check_invariants(room)


@pytest.mark.parametrize("single_calls", [False, True])
def test_prev_amount_gives_same_order_as_single_calls(client, room, single_calls):
    a, b, c, d, e = [add_queued(client, room, song, HOST) for song in range(1, 6)]
    # play order differs from id order
    host_put(client, f"/room/{room}/queue/move/{c}", json={"position": 0})
    host_put(client, f"/room/{room}/queue/move/{b}", json={"position": 1})
    for _ in range(4):
        host_put(client, f"/room/{room}/queue/next")  # c, b, a played, d plays
    assert order(room) == [d, e]

    if single_calls:
        for _ in range(3):
            assert host_put(client, f"/room/{room}/queue/prev").status_code == 200
    else:
        assert host_put(client, f"/room/{room}/queue/prev", params={"amount": 3}).status_code == 200
    assert order(room) == [c, b, a, d, e]
    rows = by_id(room)
    assert rows[c].state == "playing"
    assert all(rows[entry].state == "queued" and rows[entry].played_at is None for entry in (b, a, d, e))
    check_invariants(room)


def test_prev_after_the_last_song_ended(client, room, three):
    for _ in range(4):
        host_put(client, f"/room/{room}/queue/next")
    assert playing(room) == []
    assert host_put(client, f"/room/{room}/queue/prev").status_code == 200
    assert order(room) == [three[2]]
    assert states(room) == {three[0]: "played", three[1]: "played", three[2]: "playing"}
    check_invariants(room)


# --- request again ---


def test_request_queued_song_again_keeps_state(client, room, three):
    before = snapshot(room)
    assert add_requested(client, room, 2, OTHER) == three[1]
    assert snapshot(room) == before
    check_invariants(room)


def test_request_playing_song_again_keeps_state(client, room, started):
    before = snapshot(room)
    assert add_requested(client, room, 1, OTHER) == started[0]
    assert snapshot(room) == before
    check_invariants(room)


# --- ban / remove, more cases ---


def test_ban_playing_entry(client, room, started):
    song = by_id(room)[started[0]].song_id
    assert host_put(client, f"/room/{room}/queue/ban/{song}").status_code == 200
    assert started[0] not in by_id(room)
    assert playing(room) == []
    assert order(room) == [started[1], started[2]]
    check_invariants(room)


def test_ban_removes_history_and_pending_with_votes(client, room, started, session):
    host_put(client, f"/room/{room}/queue/next")  # started[0] is played
    pending = add_requested(client, room, 9)
    gone = [started[0], pending]
    for entry in gone:
        host_put(client, f"/room/{room}/queue/ban/{by_id(room)[entry].song_id}")
    rows = by_id(room)
    assert all(entry not in rows for entry in gone)
    assert session.exec(select(Vote).where(col(Vote.queue_item_id).in_(gone))).all() == []
    check_invariants(room)


def test_ban_twice_gives_one_ban_row(client, room, session):
    host_put(client, f"/room/{room}/queue/ban/1")
    assert host_put(client, f"/room/{room}/queue/ban/1").status_code == 200
    assert len(session.exec(select(RoomBan).where(RoomBan.room_id == room)).all()) == 1


def test_remove_playing_entry(client, room, started):
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/{started[0]}").status_code == 200
    assert playing(room) == []
    assert order(room) == [started[1], started[2]]
    check_invariants(room)
    assert host_put(client, f"/room/{room}/queue/toggle").status_code == 409


def test_remove_requested_entry(client, room, three, session):
    pending = add_requested(client, room, 9, OTHER)
    before = order(room)
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/{pending}").status_code == 200
    assert pending not in by_id(room)
    assert order(room) == before
    assert session.exec(select(Vote).where(Vote.queue_item_id == pending)).all() == []
    check_invariants(room)


def test_remove_entry_of_other_room_is_404(client, services):
    room_a = create_room(client, "a")
    room_b = create_room(client, "b")
    entry = add_queued(client, room_a, 1)
    as_user(client, HOST)
    assert client.delete(f"/room/{room_b}/queue/item/{entry}").status_code == 404
    assert entry in by_id(room_a)


# --- history and payload ---


def test_history_newest_first_and_max_ten(client, room):
    entries = [add_queued(client, room, song, HOST) for song in range(1, 13)]
    for _ in entries:
        host_put(client, f"/room/{room}/queue/next")
    history = queue_of(client, room)["history"]
    # entries[-1] plays, the 11 others are played
    assert [e["id"] for e in history] == list(reversed(entries[1:11]))


def test_host_routes_give_no_my_vote(client, room, three):
    entry = add_requested(client, room, 9, HOST)  # the host votes up as a guest too
    responses = [
        host_put(client, f"/room/{room}/queue/temp_accept/{entry}"),
        host_put(client, f"/room/{room}/queue/move/{entry}", json={"position": 0}),
        host_put(client, f"/room/{room}/queue/next"),
        host_put(client, f"/room/{room}/queue/toggle"),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert response.json()["entry"]["my_vote"] is None


def test_played_at_is_iso(client, room, three):
    response = host_put(client, f"/room/{room}/queue/next")
    played_at = response.json()["entry"]["played_at"]
    assert isinstance(datetime.datetime.fromisoformat(played_at), datetime.datetime)
    body = queue_of(client, room)
    assert body["order"][0]["played_at"] == played_at
    assert [e["played_at"] for e in body["order"][1:]] == [None, None]


def test_pending_oldest_first(client, room):
    ids = [add_requested(client, room, song) for song in (3, 1, 2)]
    assert [e["id"] for e in queue_of(client, room)["pending"]] == ids


# --- songs lookup ---


@pytest.mark.parametrize(
    "fail",
    [
        lambda route: route.respond(500),
        lambda route: route.mock(side_effect=httpx.ConnectError("down")),
    ],
    ids=["5xx", "down"],
)
def test_song_lookup_failure_is_502(client, room, services, fail):
    add_queued(client, room, 1)
    fail(services["by_ids"])
    as_user(client, GUEST)
    assert client.get(f"/room/{room}/queue").status_code == 502


def test_song_lookup_partial_miss_is_502(client, room, services):
    add_queued(client, room, 1)
    add_queued(client, room, 2)
    services["by_ids"].respond(200, json={"songs": [fake_song(1)]})
    as_user(client, GUEST)
    assert client.get(f"/room/{room}/queue").status_code == 502


def test_empty_queue_makes_no_song_call(client, room, services):
    queue_of(client, room)
    assert services["by_ids"].call_count == 0


# --- events ---


def test_move_publishes_ordered(client, room, three, published):
    host_put(client, f"/room/{room}/queue/move/{three[2]}", json={"position": 0})
    assert (room, {"topic": "queue", "type": "ordered", "entry_id": three[2]}) in published


def test_unban_publishes_unbanned(client, room, published):
    as_user(client, HOST)
    client.delete(f"/room/{room}/queue/ban/1")
    assert (room, {"topic": "queue", "type": "unbanned", "song_id": 1}) in published


def test_toggle_publishes_state(client, room, started, published):
    host_put(client, f"/room/{room}/queue/toggle")
    host_put(client, f"/room/{room}/queue/toggle")
    events = [e for _, e in published if e["type"] in ("paused", "playing")]
    assert events[-2:] == [
        {"topic": "queue", "type": "paused", "entry_id": started[0]},
        {"topic": "queue", "type": "playing", "entry_id": started[0]},
    ]


def test_next_and_prev_publish_playing(client, room, three, published):
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/next")
    host_put(client, f"/room/{room}/queue/prev")
    events = [e for r, e in published if r == room and e["type"] == "playing"]
    assert [e["entry_id"] for e in events] == [three[0], three[1], three[0]]
