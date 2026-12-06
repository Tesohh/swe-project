"""Votes on queue entries, from many guests. A guest is known by its session cookie."""

import re

from conftest import GUEST_COOKIE, queued_room


def test_votes_add_up(host, guest, make_guest):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)
    entry_id = entry["id"]

    for _ in range(2):
        response = make_guest().vote(room_id, entry_id)
        assert response.status_code == 200, response.text
        assert response.json()["entry"]["my_vote"] == 1

    pending = host.queue(room_id)["pending"][0]
    assert pending["score"] == 3
    assert pending["my_vote"] is None


def test_vote_again_replaces_the_vote(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]

    for _ in range(3):
        assert guest.vote(room_id, entry_id).status_code == 200
    pending = guest.queue(room_id)["pending"][0]
    assert (pending["score"], pending["my_vote"]) == (1, 1)


def test_new_session_is_a_new_voter(host, guest, make_guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    other = make_guest()
    assert other.vote(room_id, entry_id).json()["entry"]["score"] == 2
    assert other.guest_id != guest.guest_id


def test_downvote_and_unvote(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]

    entry = host.vote(room_id, entry_id, "down").json()["entry"]
    assert (entry["score"], entry["my_vote"], entry["playable"]) == (0, -1, False)

    entry = host.client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}").json()["entry"]
    assert (entry["score"], entry["my_vote"], entry["playable"]) == (1, None, True)


def test_entry_without_upvote_is_not_played(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    host.accept(room_id, entry_id)
    guest.client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}")

    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 409

    guest.vote(room_id, entry_id)
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 200


def test_vote_on_missing_entry_is_404(host, guest):
    room_id = host.create_room()
    assert guest.vote(room_id, 999999999).status_code == 404


def test_vote_in_missing_room_is_404(guest):
    assert guest.vote(999999999, 1).status_code == 404


def test_bad_direction_is_422(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    assert guest.vote(room_id, entry_id, "sideways").status_code == 422


def test_unvote_without_vote_changes_nothing(host, guest, make_guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]

    response = make_guest().client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}")
    assert response.status_code == 200
    entry = response.json()["entry"]
    assert (entry["score"], entry["my_vote"]) == (1, None)


def test_unvote_of_missing_entry_is_404(host, guest):
    room_id = host.create_room()
    assert guest.client.delete(f"/api/room/{room_id}/queue/vote/999999999").status_code == 404


def test_invalid_guest_cookie_is_replaced(host, make_guest):
    room_id = host.create_room()
    caller = make_guest()
    caller.cookies[GUEST_COOKIE] = "bad.id"
    caller.client.headers["Cookie"] = f"{GUEST_COOKIE}=bad.id"

    entry = caller.request_ok(room_id, 1)
    assert caller.guest_id != "bad.id"
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", caller.guest_id)
    assert entry["added_by"] == caller.guest_id


def test_my_vote_in_order(host, guest, make_guest):
    room_id, ids = queued_room(host, guest, [1, 2])
    other = make_guest()
    other.vote(room_id, ids[1], "down")

    assert [e["my_vote"] for e in guest.queue(room_id)["order"]] == [1, 1]
    assert [e["my_vote"] for e in other.queue(room_id)["order"]] == [None, -1]
    assert [e["my_vote"] for e in host.queue(room_id)["order"]] == [None, None]
    assert [e["score"] for e in host.queue(room_id)["order"]] == [1, 0]
