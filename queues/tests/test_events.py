import asyncio
import threading
from types import SimpleNamespace

import pytest

import src.room.router
from src.access import RoomAccess
from src.events import Broadcaster, events
from src.room.router import stream_room_events
from tests.helpers import create_room, host_put

OPEN = RoomAccess(is_host=False, password_hash=None)


def test_publish_from_other_thread_reaches_subscriber():
    async def run() -> dict:
        hub = Broadcaster()
        queue = hub.subscribe(1)
        threading.Thread(target=hub.publish, args=(1, {"topic": "queue"})).start()
        return await asyncio.wait_for(queue.get(), timeout=2)

    assert asyncio.run(run()) == {"topic": "queue"}


def test_other_room_gets_nothing():
    async def run() -> bool:
        hub = Broadcaster()
        queue = hub.subscribe(1)
        hub.publish(2, {"topic": "queue"})
        await asyncio.sleep(0.05)
        return queue.empty()

    assert asyncio.run(run())


def test_every_subscriber_gets_the_event():
    async def run() -> list[dict]:
        hub = Broadcaster()
        queues = [hub.subscribe(1), hub.subscribe(1)]
        hub.publish(1, {"n": 1})
        return [await asyncio.wait_for(q.get(), timeout=2) for q in queues]

    assert asyncio.run(run()) == [{"n": 1}, {"n": 1}]


def test_unsubscribe_stops_events():
    async def run() -> bool:
        hub = Broadcaster()
        queue = hub.subscribe(1)
        hub.unsubscribe(1, queue)
        hub.publish(1, {"topic": "queue"})
        await asyncio.sleep(0.05)
        return queue.empty()

    assert asyncio.run(run())


def test_unsubscribe_unknown_room_is_ok():
    Broadcaster().unsubscribe(5, asyncio.Queue())


def test_publish_without_subscribers_is_ok():
    Broadcaster().publish(5, {"topic": "queue"})


def test_sse_unknown_room_sends_missing(client):
    response = client.get("/room/999/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: room" in response.text
    assert '"type":"missing"' in response.text.replace(" ", "")


def test_room_id_route_does_not_shadow_mine(client):
    create_room(client)
    assert isinstance(client.get("/room/mine").json(), list)


def test_unsubscribe_one_keeps_the_other():
    async def run() -> tuple[bool, dict]:
        hub = Broadcaster()
        gone, kept = hub.subscribe(1), hub.subscribe(1)
        hub.unsubscribe(1, gone)
        hub.publish(1, {"n": 1})
        got = await asyncio.wait_for(kept.get(), timeout=2)
        return gone.empty(), got

    assert asyncio.run(run()) == (True, {"n": 1})


def test_closed_loop_subscriber_does_not_break_route(client, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client)

    async def subscribe() -> None:
        events.subscribe(room_id)

    loop = asyncio.new_event_loop()
    loop.run_until_complete(subscribe())
    loop.close()

    assert host_put(client, f"/room/edit/{room_id}", json={"description": "d"}).status_code == 200


def test_sse_stream_yields_published_event(client, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client)

    async def run():
        stream = stream_room_events(room_id, OPEN)
        task = asyncio.create_task(anext(stream))
        while not events._subs.get(room_id):
            await asyncio.sleep(0.01)
        events.publish(room_id, {"topic": "queue", "type": "voted"})
        sent = await asyncio.wait_for(task, timeout=2)
        await stream.aclose()
        return sent

    sent = asyncio.run(run())
    assert sent.event == "queue"
    assert sent.data == {"topic": "queue", "type": "voted"}


def test_sse_stream_sends_ping_on_timeout(client, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client)

    async def timeout(awaitable, timeout):
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(src.room.router, "asyncio", SimpleNamespace(wait_for=timeout))

    async def run():
        stream = stream_room_events(room_id, OPEN)
        sent = await anext(stream)
        await stream.aclose()
        return sent

    sent = asyncio.run(run())
    assert sent.comment == "ping"
    assert sent.data is None


def test_sse_stream_close_unsubscribes(client, monkeypatch):
    monkeypatch.setattr(events, "_subs", {})
    room_id = create_room(client)

    async def run() -> int:
        stream = stream_room_events(room_id, OPEN)
        task = asyncio.create_task(anext(stream))
        while not events._subs.get(room_id):
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await stream.aclose()
        return len(events._subs[room_id])

    assert asyncio.run(run()) == 0
