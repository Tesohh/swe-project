"""Writes to one room from many threads at once. The row lock on the room must keep the order valid."""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlmodel import Session, select

import src.db
import src.main
from src.models import Vote
from src.queue import order
from tests.conftest import GUEST
from tests.helpers import add_queued, add_requested, by_id, check_invariants, create_room, entries, host_put, request_song


def _in_session(func, *args):
    with Session(src.db.engine) as session:
        return func(session, *args)


def test_parallel_accepts_keep_dense_order(client, services):
    room = create_room(client)
    ids = [add_requested(client, room, song) for song in range(1, 9)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda entry: _in_session(order.accept_entry, room, entry), ids))

    check_invariants(room)


def test_parallel_moves_keep_dense_order(client, services):
    room = create_room(client)
    ids = [add_queued(client, room, song) for song in range(1, 7)]

    jobs = [(entry, position) for entry in ids for position in (0, 5, 2)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda job: _in_session(order.move, room, *job), jobs))

    check_invariants(room)


def test_parallel_votes_count_once_per_guest(client, services):
    room = create_room(client)
    entry = add_requested(client, room, 1, GUEST)
    users = [f"guest-{100 + n}" for n in range(10)]

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(lambda user: _in_session(order.set_vote, room, entry, user, 1), users * 2))

    with Session(src.db.engine) as session:
        assert order.score_of(session, entry) == 11


def _request(room: int, song: int, user: int):
    # each thread has its own client, because the cookies differ
    client = TestClient(src.main.app, base_url="https://testserver", raise_server_exceptions=False)
    return request_song(client, room, song, user)


def test_parallel_requests_make_one_entry_with_one_vote_per_guest(client, services):
    room = create_room(client)
    users = [100 + n for n in range(5)] * 2

    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(lambda user: _request(room, 1, user), users))

    assert [response.status_code for response in responses] == [201] * 10
    assert len(entries(room)) == 1
    with Session(src.db.engine) as session:
        assert len(session.exec(select(Vote)).all()) == 5


def test_parallel_requests_of_played_songs_keep_dense_order(client, services):
    room = create_room(client)
    for song in range(1, 5):
        add_queued(client, room, song)
    for _ in range(5):
        host_put(client, f"/room/{room}/queue/next")
    assert {entry.state for entry in by_id(room).values()} == {"played"}

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda song: _request(room, song, GUEST), [1, 2, 3, 4] * 2))

    assert [response.status_code for response in responses] == [201] * 8
    assert {entry.state for entry in by_id(room).values()} == {"queued"}
    check_invariants(room)


def test_ban_and_requests_in_parallel_leave_no_entry(client, services):
    room = create_room(client)
    add_requested(client, room, 1)

    with ThreadPoolExecutor(max_workers=9) as pool:
        requests = [pool.submit(_request, room, 1, 100 + n) for n in range(8)]
        pool.submit(_in_session, order.ban, room, 1).result()
        codes = {request.result().status_code for request in requests}

    # 404: the ban removed the entry before its payload was read
    assert codes <= {201, 404, 409}
    assert entries(room) == []
