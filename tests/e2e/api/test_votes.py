"""Votes on queue entries, from many guests. A guest is known by its session cookie."""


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
