"""Votes on queue entries, from many users."""


def test_votes_add_up(host, guest, make_user):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)
    entry_id = entry["id"]

    for _ in range(2):
        voter = make_user("voter")
        response = voter.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}")
        assert response.status_code == 200, response.text
        assert response.json()["entry"]["my_vote"] == 1

    pending = host.queue(room_id)["pending"][0]
    assert pending["score"] == 3
    assert pending["my_vote"] is None


def test_vote_again_replaces_the_vote(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]

    for _ in range(3):
        guest.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}")
    assert guest.queue(room_id)["pending"][0]["score"] == 1


def test_downvote_and_unvote(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]

    entry = host.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}", params={"direction": "down"}).json()["entry"]
    assert (entry["score"], entry["my_vote"], entry["playable"]) == (0, -1, False)

    entry = host.client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}").json()["entry"]
    assert (entry["score"], entry["my_vote"], entry["playable"]) == (1, None, True)


def test_entry_without_upvote_is_not_played(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    host.accept(room_id, entry_id)
    guest.client.delete(f"/api/room/{room_id}/queue/vote/{entry_id}")

    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 409

    guest.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}")
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 200


def test_vote_on_missing_entry_is_404(host, guest):
    room_id = host.create_room()
    assert guest.client.put(f"/api/room/{room_id}/queue/vote/999999999").status_code == 404
