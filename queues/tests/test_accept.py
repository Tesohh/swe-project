"""The host accepts songs that the gate rejected."""

import httpx
import pytest
from sqlmodel import Session

import src.db
from src.models import QUEUE_STATES, QueueItem
from src.queue.gate import DOES_NOT_FIT, NOT_MUSIC
from src.queue.order import MAX_OPEN_REQUESTS, MAX_REJECTED, MAX_REJECTED_HOST
from tests.conftest import GUEST, HOST, OTHER, tagged_song
from tests.helpers import add_queued, add_requested, as_user, by_id, check_invariants, create_room, guest_id_of, host_put, order


def result_of(client, room: int, song: int, user: int = GUEST) -> QueueItem:
    """The entry of a new request, after its download."""
    entry = add_requested(client, room, song, user)
    return by_id(room)[entry]


@pytest.fixture
def room(client) -> int:
    return create_room(client)


def save(room: int, song: int, *, user: int = GUEST, state: str = "rejected", reason: str | None = NOT_MUSIC, by_gate: bool = True) -> int:
    with Session(src.db.engine) as session:
        entry = QueueItem(room_id=room, song_id=song, state=state, reject_reason=reason, gate_rejected=by_gate, added_by=guest_id_of(user))
        session.add(entry)
        session.commit()
        return entry.id  # type: ignore[return-value]


def rejected(client, room: int, user: int) -> list[dict]:
    as_user(client, user)
    return client.get(f"/room/{room}/queue").json()["rejected"]


def accept(client, room: int, entry: int):
    return host_put(client, f"/room/{room}/queue/temp_accept/{entry}")


def test_who_sees_which_rejections(client, room):
    music = save(room, 1)
    fit = save(room, 2, user=OTHER, reason=DOES_NOT_FIT)
    failed = save(room, 3, reason="The download failed", by_gate=False)
    mine = save(room, 4, user=HOST, reason="The download failed", by_gate=False)
    save(create_room(client, "other room"), 5)

    host = rejected(client, room, HOST)
    assert [(e["id"], e["reject_reason"], e["can_accept"]) for e in host] == [
        (mine, "The download failed", False),
        (fit, DOES_NOT_FIT, True),
        (music, NOT_MUSIC, True),
    ]
    assert [e["added_by"] for e in host] == [guest_id_of(HOST), None, None]
    assert [(e["id"], e["can_accept"]) for e in rejected(client, room, GUEST)] == [(failed, False), (music, True)]
    assert [e["id"] for e in rejected(client, room, OTHER)] == [fit]


def test_limits_of_the_rejected_list(client, room):
    ids = [save(room, song) for song in range(1, MAX_REJECTED_HOST + 3)][::-1]
    assert [e["id"] for e in rejected(client, room, HOST)] == ids[:MAX_REJECTED_HOST]
    assert [e["id"] for e in rejected(client, room, GUEST)] == ids[:MAX_REJECTED]


@pytest.mark.parametrize("reason", [NOT_MUSIC, DOES_NOT_FIT])
def test_accept(client, room, published, reason):
    first = add_queued(client, room, 1)
    entry = save(room, 2, reason=reason)
    published.clear()

    response = accept(client, room, entry)
    assert response.status_code == 200, response.text
    body = response.json()["entry"]
    assert (body["state"], body["position"], body["reject_reason"], body["can_accept"], body["added_by"]) == ("queued", 1, None, False, None)
    assert order(room) == [first, entry]
    assert published == [(room, {"topic": "queue", "type": "accepted", "entry_id": entry})]
    assert rejected(client, room, HOST) == []
    assert accept(client, room, entry).status_code == 409
    check_invariants(room)


def test_accept_is_valid_only_for_one_room(client, room, services):
    services["download"].mock(side_effect=lambda request, song_id: httpx.Response(200, json={"song": tagged_song(int(song_id), "not_music")}))
    assert accept(client, room, add_requested(client, room, 1)).status_code == 200
    other = create_room(client, "other")
    assert result_of(client, other, 1).state == "rejected"


def test_failed_download_cannot_be_accepted(client, room, services, published):
    services["download"].respond(502)
    entry = add_requested(client, room, 1)
    published.clear()
    response = accept(client, room, entry)
    assert response.status_code == 409
    assert "no audio file" in response.json()["detail"]
    assert by_id(room)[entry].state == "rejected"
    assert published == []


@pytest.mark.parametrize("state", QUEUE_STATES)
def test_can_accept_agrees_with_the_route(client, room, state):
    entry = save(room, 1, state=state, reason=None, by_gate=False)
    as_user(client, GUEST)
    queue = client.get(f"/room/{room}/queue").json()
    [seen] = queue["order"] + queue["pending"] + queue["rejected"] + queue["history"]
    assert seen["can_accept"] is (state == "requested")
    assert (accept(client, room, entry).status_code == 200) is seen["can_accept"]


def test_accept_works_when_the_guest_is_at_the_limit(client, room):
    entry = save(room, 50)
    for song in range(1, MAX_OPEN_REQUESTS + 1):
        save(room, song, state="requested", reason=None, by_gate=False)
    assert accept(client, room, entry).status_code == 200


def test_only_the_host_can_accept(client, room):
    entry = save(room, 1)
    as_user(client, OTHER)
    assert client.put(f"/room/{room}/queue/temp_accept/{entry}").status_code == 403
    assert by_id(room)[entry].state == "rejected"


def test_request_again_clears_the_rejection(client, room):
    entry = save(room, 1)
    add_requested(client, room, 1)
    row = by_id(room)[entry]
    assert (row.state, row.reject_reason, row.gate_rejected) == ("requested", None, False)
