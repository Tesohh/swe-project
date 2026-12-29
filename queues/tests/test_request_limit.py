"""The limit of open requests per guest in one room."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session

import src.db
from src.models import ORDERED_STATES, QUEUE_STATES, QueueItem
from src.queue import order
from src.queue.gate import Verdict
from tests.conftest import GUEST, HOST, OTHER, fake_song
from tests.helpers import as_user, by_id, check_invariants, create_room, entries, guest_id_of, host_put, other_client, request_song, settle

LIMIT = order.MAX_OPEN_REQUESTS
FULL = range(1, LIMIT + 1)  # songs that fill the limit of one guest
SONG = 50  # the song of the request under test


@pytest.fixture
def room(client) -> int:
    return create_room(client)


def save(room: int, song: int, state: str, user: int = GUEST) -> int:
    """Saves an entry with no request and no download."""
    entry = QueueItem(room_id=room, song_id=song, state=state, added_by=guest_id_of(user), position=song if state in ORDERED_STATES else None)
    with Session(src.db.engine) as session:
        session.add(entry)
        session.commit()
        return entry.id  # type: ignore[return-value]


def fill(room: int, user: int = GUEST) -> list[int]:
    return [save(room, song, "queued", user) for song in FULL]


def know(services, song: int | None) -> None:
    """The lookup gives this song id for each query."""
    services["lookup"].mock(return_value=httpx.Response(200, json={"song_id": song}))


def assert_at_limit(response) -> None:
    assert response.status_code == 409, response.text
    assert f"{LIMIT} open requests" in response.json()["detail"]


@pytest.mark.parametrize("state", QUEUE_STATES)
def test_only_open_states_count(client, room, state):
    for song in FULL[:-1]:
        save(room, song, "queued")
    save(room, LIMIT, state)

    response = request_song(client, room, SONG)
    if state in ("downloading", "requested", "queued"):
        assert_at_limit(response)
    else:
        assert response.status_code == 201


def test_requests_up_to_the_limit(client, room, published):
    assert [request_song(client, room, song).status_code for song in FULL] == [201] * LIMIT
    settle(client)
    published.clear()

    assert_at_limit(request_song(client, room, SONG))
    assert len(entries(room)) == LIMIT
    assert published == []


def test_host_has_no_limit(client, room):
    fill(room, HOST)
    assert request_song(client, room, SONG, HOST).status_code == 201


def test_host_of_other_room_has_the_limit(client, room):
    create_room(client, "bar", host=OTHER)
    fill(room, OTHER)
    assert_at_limit(request_song(client, room, SONG, OTHER))


def test_entries_of_other_guest_do_not_count(client, room):
    fill(room, OTHER)
    assert request_song(client, room, SONG).status_code == 201


def test_entries_in_other_room_do_not_count(client, room):
    fill(create_room(client, "bar"))
    assert request_song(client, room, SONG).status_code == 201


@pytest.mark.parametrize("how", ["played", "rejected", "removed", "banned"])
def test_slot_becomes_free(client, room, session, how):
    first = save(room, 1, "downloading" if how == "rejected" else "queued")
    for song in FULL[1:]:
        save(room, song, "queued")
    assert_at_limit(request_song(client, room, SONG))

    if how == "played":
        order.set_vote(session, room, first, guest_id_of(GUEST), 1)
        for _ in range(2):  # starts the song, then ends it
            assert host_put(client, f"/room/{room}/queue/next").status_code == 200
        assert by_id(room)[first].state == "played"
    elif how == "rejected":
        assert order.finish_download(session, room, first, Verdict("rejected", "no"))
    elif how == "removed":
        assert as_user(client, HOST).delete(f"/room/{room}/queue/item/{first}").status_code == 200
    else:
        assert host_put(client, f"/room/{room}/queue/ban/1").status_code == 200

    assert request_song(client, room, SONG).status_code == 201


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("state", ["downloading", "requested", "queued", "playing", "paused"])
def test_vote_at_the_limit(client, room, services, state, known):
    fill(room)
    entry = save(room, SONG, state, OTHER)
    know(services, SONG if known else None)

    response = request_song(client, room, SONG)
    assert response.status_code == 201, response.text
    payload = response.json()["entry"]
    assert (payload["id"], payload["state"], payload["my_vote"]) == (entry, state, 1)
    assert by_id(room)[entry].added_by == guest_id_of(OTHER)


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("state", ["rejected", "played"])
def test_closed_song_again_at_the_limit(client, room, services, state, known):
    fill(room)
    entry = save(room, SONG, state)
    know(services, SONG if known else None)

    assert_at_limit(request_song(client, room, SONG))
    assert by_id(room)[entry].state == state
    # a known song is refused before the metadata call
    assert services["metadata"].called is not known


@pytest.mark.parametrize("state", ["rejected", "played"])
def test_closed_song_again_takes_a_slot_of_the_new_guest(client, room, state):
    for song in FULL[:-1]:
        save(room, song, "queued")
    save(room, SONG, state, OTHER)

    assert request_song(client, room, SONG).status_code == 201
    assert_at_limit(request_song(client, room, SONG + 1))


def test_known_song_that_is_not_in_the_room(client, room, services):
    fill(room)
    know(services, SONG)
    assert_at_limit(request_song(client, room, SONG))
    assert not services["metadata"].called


@pytest.mark.parametrize("known", [True, False])
def test_ban_error_comes_first(client, room, services, session, known):
    fill(room)
    order.ban(session, room, SONG)
    know(services, SONG if known else None)

    response = request_song(client, room, SONG)
    assert (response.status_code, response.json()["detail"]) == (409, "Song is banned in this room")


def test_parallel_requests_in_threads_do_not_pass_the_limit(client, room):
    songs = range(SONG, SONG + 8)
    barrier = Barrier(len(songs))

    def request(song: int) -> int:
        with Session(src.db.engine) as session:
            barrier.wait(timeout=20)
            try:
                order.request_entry(session, room, song, guest_id_of(GUEST), is_host=False)
            except HTTPException as err:
                return err.status_code
        return 201

    with ThreadPoolExecutor(max_workers=len(songs)) as pool:
        codes = list(pool.map(request, songs))

    assert sorted(codes) == [201] * LIMIT + [409] * (len(songs) - LIMIT)
    assert len(entries(room)) == LIMIT


def test_parallel_http_requests_do_not_pass_the_limit(client, room, services):
    songs = range(SONG, SONG + 8)
    waiting = 0
    all_wait = asyncio.Event()

    async def metadata(request: httpx.Request) -> httpx.Response:
        # each request passes the early check before the first entry is written
        nonlocal waiting
        waiting += 1
        if waiting == len(songs):
            all_wait.set()
        await asyncio.wait_for(all_wait.wait(), timeout=20)
        song = int(json.loads(request.content)["query"].rsplit("=", 1)[1])
        return httpx.Response(200, json={"song": fake_song(song)})

    services["metadata"].mock(side_effect=metadata)
    with ThreadPoolExecutor(max_workers=len(songs)) as pool:
        responses = list(pool.map(lambda song: request_song(other_client(client), room, song), songs))

    settle(client)
    assert sorted(response.status_code for response in responses) == [201] * LIMIT + [409] * (len(songs) - LIMIT)
    assert len(entries(room)) == LIMIT
    check_invariants(room)
