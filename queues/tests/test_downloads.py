"""The background download of a requested song, and the audio gate."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

import src.db
from src.models import QueueItem, Vote
from src.queue import downloads as module
from src.queue import order as order_module
from src.queue.gate import NOT_MUSIC, Verdict, audio_gate
from tests.conftest import GUEST, HOST, OTHER, fake_song, new_client, tagged_song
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
    other_client,
    request_song,
    settle,
)

FAILED = module.DOWNLOAD_FAILED


@pytest.fixture
def room(client) -> int:
    return create_room(client)


@pytest.fixture(autouse=True)
def fast_retry(monkeypatch):
    monkeypatch.setattr(module, "RETRY_SECONDS", 0.01)


def wait_until(condition) -> None:
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def answer(services, quality: str | None) -> None:
    """Each download gives a song with this tagger quality, or with no tagger result."""

    def download(request, song_id):
        song = fake_song(int(song_id)) if quality is None else tagged_song(int(song_id), quality)
        return httpx.Response(200, json={"song": song})

    services["download"].mock(side_effect=download)


class SlowDownloads:
    """Downloads that wait for finish(song id). They give good songs."""

    def __init__(self) -> None:
        self.started: list[int] = []
        self._go: dict[int, threading.Event] = {}

    def _event(self, song_id: int) -> threading.Event:
        return self._go.setdefault(song_id, threading.Event())

    async def answer(self, request, song_id):
        song = int(song_id)
        self.started.append(song)
        while not self._event(song).is_set():
            await asyncio.sleep(0.01)
        return httpx.Response(200, json={"song": tagged_song(song, "good")})

    def finish(self, *song_ids: int) -> None:
        for song_id in song_ids:
            self._event(song_id).set()


@pytest.fixture
def slow(services) -> SlowDownloads:
    control = SlowDownloads()
    services["download"].mock(side_effect=control.answer)
    return control


def start(client, room: int, song: int, user: int = GUEST) -> int:
    response = request_song(client, room, song, user)
    assert response.status_code == 201, response.text
    return response.json()["entry"]["id"]


def queue_of(client, room: int, user: int = GUEST) -> dict:
    as_user(client, user)
    response = client.get(f"/room/{room}/queue")
    assert response.status_code == 200, response.text
    return response.json()


def types(published, room: int) -> list[str]:
    return [event["type"] for room_id, event in published if room_id == room]


# --- gate ---


def test_gate_verdicts():
    assert audio_gate(tagged_song(1, "good")) == Verdict("queued")
    assert audio_gate(tagged_song(1, "not_music")) == Verdict("rejected", NOT_MUSIC, by_gate=True)
    assert audio_gate(fake_song(1)) == Verdict("requested")


def test_good_song_goes_to_the_end_of_the_order(client, room, services, published):
    first = add_queued(client, room, 1)
    answer(services, "good")
    published.clear()
    entry = add_requested(client, room, 2)
    assert by_id(room)[entry].state == "queued"
    assert order(room) == [first, entry]
    assert published == [
        (room, {"topic": "queue", "type": "downloading", "entry_id": entry}),
        (room, {"topic": "queue", "type": "queued", "entry_id": entry}),
    ]
    check_invariants(room)


def test_song_that_is_not_music_is_rejected(client, room, services, published):
    answer(services, "not_music")
    entry = add_requested(client, room, 1)
    queue = queue_of(client, room)
    assert (queue["order"], queue["pending"], queue["history"]) == ([], [], [])
    assert [(e["id"], e["state"], e["reject_reason"], e["position"]) for e in queue["rejected"]] == [(entry, "rejected", NOT_MUSIC, None)]
    assert published[-1] == (room, {"topic": "queue", "type": "rejected", "entry_id": entry})
    check_invariants(room)


def test_song_with_no_tagger_result_waits_for_the_host(client, room, published):
    entry = add_requested(client, room, 1)
    assert [(e["id"], e["state"]) for e in queue_of(client, room)["pending"]] == [(entry, "requested")]
    assert published[-1] == (room, {"topic": "queue", "type": "requested", "entry_id": entry})
    assert host_put(client, f"/room/{room}/queue/temp_accept/{entry}").status_code == 200


# --- downloading ---


def test_downloading_entry_is_pending_and_gets_votes(client, room, slow):
    entry = start(client, room, 1)
    as_user(client, OTHER)
    assert client.put(f"/room/{room}/queue/vote/{entry}").json()["entry"]["score"] == 2
    queue = queue_of(client, room)
    assert [(e["state"], e["position"], e["score"]) for e in queue["pending"]] == [("downloading", None, 2)]
    assert queue["order"] == queue["rejected"] == []


def test_entry_that_changes_during_the_queue_read_is_not_lost(client, room, services, slow):
    slow.finish(1)
    add_requested(client, room, 1)
    entry = start(client, room, 2)
    wait_until(lambda: 2 in slow.started)

    async def songs(request):
        # the order is read, and then the download of the pending entry ends
        slow.finish(2)
        await asyncio.to_thread(wait_until, lambda: entry in order(room))
        return httpx.Response(200, json={"songs": [fake_song(int(n)) for n in request.url.params.get_list("ids")]})

    services["by_ids"].mock(side_effect=songs)
    queue = queue_of(client, room)
    assert [(e["id"], e["state"]) for e in queue["order"] + queue["pending"]][1:] == [(entry, "downloading")]


def test_short_download_goes_before_a_long_one(client, room, slow):
    long, short = start(client, room, 1), start(client, room, 2)
    slow.finish(2)
    wait_until(lambda: order(room) == [short])
    slow.finish(1)
    settle(client)
    assert order(room) == [short, long]
    check_invariants(room)


def test_next_with_only_downloading_entries(client, room, slow):
    entry = start(client, room, 1)
    assert host_put(client, f"/room/{room}/queue/next").status_code == 409
    assert by_id(room)[entry].state == "downloading"


def test_next_ends_the_last_song_during_a_download(client, room, slow):
    slow.finish(1)
    played = add_requested(client, room, 1)
    host_put(client, f"/room/{room}/queue/next")
    entry = start(client, room, 2)
    assert host_put(client, f"/room/{room}/queue/next").json()["entry"] is None
    assert {e.id: e.state for e in by_id(room).values()} == {played: "played", entry: "downloading"}


@pytest.mark.parametrize("state", ["downloading", "rejected"])
def test_host_cannot_accept_or_move(client, room, services, slow, state):
    if state == "rejected":
        services["download"].respond(502)
    entry = start(client, room, 1)
    if state == "rejected":
        settle(client)
    assert host_put(client, f"/room/{room}/queue/temp_accept/{entry}").status_code == 409
    assert host_put(client, f"/room/{room}/queue/move/{entry}", json={"position": 0}).status_code == 409
    assert by_id(room)[entry].state == state


def test_parallel_downloads_have_a_limit(client, room, slow):
    songs = range(1, module.MAX_DOWNLOADS + 3)
    for song in songs:
        start(client, room, song, HOST)
    wait_until(lambda: len(slow.started) == module.MAX_DOWNLOADS)
    slow.finish(1)
    wait_until(lambda: len(order(room)) == 1)
    wait_until(lambda: len(slow.started) == module.MAX_DOWNLOADS + 1)
    slow.finish(*songs)
    settle(client)
    assert len(order(room)) == len(songs)
    check_invariants(room)


def test_no_database_connection_during_the_download(client, room, slow):
    start(client, room, 1)
    wait_until(lambda: slow.started)
    assert src.db.engine.pool.checkedout() == 0


# --- failures ---


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        ({"return_value": httpx.Response(502, json={"detail": "Download failed: /srv/songs/1.mp3.part http://media/x"})}, FAILED),
        ({"return_value": httpx.Response(404, json={"detail": "No song with id 1"})}, FAILED),
        ({"return_value": httpx.Response(422, json={"detail": "The song is too long. The maximum is 30 minutes"})}, "The song is too long. The maximum is 30 minutes"),
        ({"return_value": httpx.Response(422, json={"detail": [{"loc": ["path"]}]})}, FAILED),
        ({"return_value": httpx.Response(200, json={})}, FAILED),
        ({"side_effect": httpx.ReadTimeout("slow")}, FAILED),
        ({"side_effect": RuntimeError("secret")}, FAILED),
    ],
    ids=["502", "404", "422", "422 list", "bad body", "timeout", "unexpected"],
)
def test_failed_download_is_rejected(client, room, services, published, result, reason):
    services["download"].mock(**result)
    entry = add_requested(client, room, 1)
    assert [(e["id"], e["reject_reason"]) for e in queue_of(client, room)["rejected"]] == [(entry, reason)]
    assert types(published, room) == ["downloading", "rejected"]


def test_songs_that_are_not_reachable_are_tried_again(client, room, services):
    down = [httpx.ConnectError("down"), httpx.RemoteProtocolError("restart")]
    services["download"].mock(side_effect=[*down, httpx.Response(200, json={"song": tagged_song(1, "good")})])
    entry = add_requested(client, room, 1)
    assert order(room) == [entry]


def test_songs_service_down_for_a_long_time_rejects(client, room, services, monkeypatch):
    monkeypatch.setattr(module, "UNREACHABLE_SECONDS", 0.0)
    services["download"].mock(side_effect=httpx.ConnectError("down"))
    entry = add_requested(client, room, 1)
    assert by_id(room)[entry].reject_reason == FAILED


def test_result_is_saved_after_a_database_error(client, room, services, monkeypatch):
    answer(services, "good")
    original, errors = module.finish_download, [OperationalError("UPDATE", {}, Exception("down"))] * 2

    def finish(*args):
        if errors:
            raise errors.pop()
        return original(*args)

    monkeypatch.setattr(module, "finish_download", finish)
    entry = add_requested(client, room, 1)
    assert errors == []
    assert order(room) == [entry]


def test_unexpected_error_in_the_result_rejects(client, room, services, monkeypatch):
    answer(services, "good")
    original = module.finish_download

    def finish(session, room_id, item_id, verdict):
        if verdict.state == "queued":
            raise ValueError("bug")
        return original(session, room_id, item_id, verdict)

    monkeypatch.setattr(module, "finish_download", finish)
    entry = add_requested(client, room, 1)
    assert (by_id(room)[entry].state, by_id(room)[entry].reject_reason) == ("rejected", FAILED)


# --- request again ---


def test_request_again_after_a_rejection(client, room, services, session, published):
    services["download"].respond(502)
    entry = add_requested(client, room, 1)
    answer(services, "good")

    response = request_song(client, room, 1, OTHER)
    assert (response.json()["entry"]["id"], response.json()["entry"]["state"]) == (entry, "downloading")
    settle(client)
    row = by_id(room)[entry]
    assert (row.state, row.reject_reason, row.added_by) == ("queued", None, guest_id_of(OTHER))
    assert len(session.exec(select(Vote).where(Vote.queue_item_id == entry)).all()) == 2
    assert types(published, room) == ["downloading", "rejected", "downloading", "queued"]
    check_invariants(room)


@pytest.mark.parametrize("wait", [False, True], ids=["downloading", "queued"])
def test_request_of_an_open_song_only_votes(client, room, slow, published, wait):
    entry = start(client, room, 1)
    if wait:
        slow.finish(1)
        settle(client)
    before = by_id(room)[entry].state
    published.clear()
    assert start(client, room, 1, OTHER) == entry
    wait_until(lambda: slow.started)
    assert slow.started == [1]
    assert published == [(room, {"topic": "queue", "type": "voted", "entry_id": entry, "weight": 1})]
    row = by_id(room)[entry]
    assert (row.state, row.added_by) == (before, guest_id_of(GUEST))


# --- who sees what ---


def test_only_the_requester_and_the_host_see_a_rejection(client, room, services):
    answer(services, "not_music")
    entry = add_requested(client, room, 1)
    assert [e["id"] for e in queue_of(client, room, GUEST)["rejected"]] == [entry]
    assert queue_of(client, room, OTHER)["rejected"] == []
    [seen] = queue_of(client, room, HOST)["rejected"]
    assert (seen["id"], seen["reject_reason"], seen["can_accept"], seen["added_by"]) == (entry, NOT_MUSIC, True, None)


def test_guest_id_is_shown_only_to_its_owner(client, room):
    add_queued(client, room, 1)
    add_requested(client, room, 2)
    mine, theirs = queue_of(client, room, GUEST), queue_of(client, room, OTHER)
    assert [e["added_by"] for e in mine["order"] + mine["pending"]] == [guest_id_of(GUEST)] * 2
    assert [e["added_by"] for e in theirs["order"] + theirs["pending"]] == [None, None]


# --- host actions during the download ---


def finish_and_settle(client, slow, song: int) -> None:
    wait_until(lambda: song in slow.started)
    slow.finish(song)
    settle(client)


def test_remove_during_the_download(client, room, slow, published):
    entry = start(client, room, 1)
    as_user(client, HOST)
    assert client.delete(f"/room/{room}/queue/item/{entry}").status_code == 200
    finish_and_settle(client, slow, 1)
    assert by_id(room) == {}
    assert types(published, room) == ["downloading", "deleted"]


def test_remove_and_request_again_during_the_download(client, room, slow):
    old = start(client, room, 1)
    as_user(client, HOST)
    client.delete(f"/room/{room}/queue/item/{old}")
    new = start(client, room, 1)
    assert new != old
    finish_and_settle(client, slow, 1)
    assert order(room) == [new]
    check_invariants(room)


def test_ban_during_the_download(client, room, slow, published):
    start(client, room, 1)
    assert host_put(client, f"/room/{room}/queue/ban/1").status_code == 200
    finish_and_settle(client, slow, 1)
    assert by_id(room) == {}
    assert types(published, room) == ["downloading", "banned"]


@pytest.mark.parametrize("path", ["room", "account"])
def test_room_deleted_during_the_download(client, room, slow, published, path):
    start(client, room, 1)
    as_user(client, HOST)
    url = f"/room/delete/{room}" if path == "room" else f"/internal/users/{HOST}"
    assert client.delete(url).status_code == 200
    finish_and_settle(client, slow, 1)
    assert by_id(room) == {}
    assert types(published, room) == ["downloading", "deleted"]


# --- parallel requests ---


def request_in_parallel(client, jobs: list[tuple[int, int]]) -> list[int]:
    """Requests song 1 for each (room, user) at the same time. Gives the entry ids."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(lambda job: start(other_client(client), job[0], 1, job[1]), jobs))


def test_parallel_requests_in_one_room_make_one_download(client, room, slow):
    ids = request_in_parallel(client, [(room, 100 + n) for n in range(6)])
    finish_and_settle(client, slow, 1)
    assert len(set(ids)) == 1
    assert slow.started == [1]
    assert order(room) == ids[:1]
    assert queue_of(client, room)["order"][0]["score"] == 6


def test_parallel_requests_in_two_rooms(client, room, slow):
    other = create_room(client, "other")
    first, second = request_in_parallel(client, [(room, GUEST), (other, GUEST)])
    finish_and_settle(client, slow, 1)
    assert (order(room), order(other)) == ([first], [second])


def test_parallel_results_keep_dense_order(client, room, slow):
    songs = range(1, 9)
    for song in songs:
        start(client, room, song, HOST)
    slow.finish(*songs)
    settle(client)
    assert len(order(room)) == len(songs)
    check_invariants(room)


# --- restart ---


def saved_entry(room: int, song: int) -> int:
    with Session(src.db.engine) as session:
        entry = QueueItem(room_id=room, song_id=song, state="downloading", added_by="g")
        session.add(entry)
        session.commit()
        return entry.id


def test_stop_keeps_the_entry_and_start_continues(services, slow):
    with new_client() as first:
        room = create_room(first)
        entry = start(first, room, 1)
        wait_until(lambda: slow.started)
    assert not module.downloads._tasks
    assert by_id(room)[entry].state == "downloading"

    slow.finish(1)
    with new_client() as second:
        settle(second)
        assert order(room) == [entry]


def test_songs_down_at_the_start_rejects_nothing(services):
    with new_client() as client:
        room = create_room(client)
    ids = [saved_entry(room, song) for song in range(1, module.MAX_DOWNLOADS + 3)]
    services["download"].mock(side_effect=httpx.ConnectError("not ready"))
    with new_client() as client:
        wait_until(lambda: services["download"].call_count > 3 * len(ids))
        assert {entry.state for entry in by_id(room).values()} == {"downloading"}
        answer(services, "good")
        settle(client)
    assert sorted(order(room)) == ids
    check_invariants(room)


def test_result_of_an_entry_that_is_not_downloading_changes_nothing(client, room, session):
    entry = add_requested(client, room, 1)
    assert order_module.finish_download(session, room, entry, Verdict("queued")) is None
    assert by_id(room)[entry].state == "requested"
