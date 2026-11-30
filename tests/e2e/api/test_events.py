"""Live updates (SSE) through the gateway. Caddy must not buffer them."""

import json
import queue
import threading
import time

import httpx
from httpx_sse import connect_sse

from conftest import BASE_URL

WAIT_SECONDS = 10


class Listener:
    """Reads the SSE stream of a room in a thread and keeps the events it gets."""

    def __init__(self, room_id: int):
        self.events: queue.Queue[dict] = queue.Queue()
        self._client = httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(5.0, read=None), trust_env=False)
        self._thread = threading.Thread(target=self._read, args=(room_id,), daemon=True)
        self._thread.start()

    def _read(self, room_id: int) -> None:
        try:
            with connect_sse(self._client, "GET", f"/api/room/{room_id}/events") as source:
                for sse in source.iter_sse():
                    if sse.data:
                        self.events.put(json.loads(sse.data))
        except httpx.HTTPError:
            pass  # the client closes the stream at the end of the test

    def wait_for(self, kind: str, action=None) -> dict:
        """First event of type kind. action runs again until the event arrives, so a late subscribe cannot lose it."""
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            if action is not None:
                action()
            try:
                event = self.events.get(timeout=0.5)
            except queue.Empty:
                continue
            if event["type"] == kind:
                return event
        raise AssertionError(f"no {kind} event in {WAIT_SECONDS}s")

    def close(self) -> None:
        self._client.close()


def test_queue_events_arrive(host, guest):
    room_id = host.create_room()
    entry_id = guest.request_ok(room_id, 1)["id"]
    listener = Listener(room_id)
    try:
        voted = listener.wait_for("voted", lambda: guest.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}"))
        assert voted == {"topic": "queue", "type": "voted", "entry_id": entry_id, "weight": 1}

        host.accept(room_id, entry_id)
        assert listener.wait_for("accepted")["entry_id"] == entry_id

        host.client.put(f"/api/room/{room_id}/queue/next")
        assert listener.wait_for("playing")["entry_id"] == entry_id

        host.client.delete(f"/api/room/delete/{room_id}")
        assert listener.wait_for("deleted")["topic"] == "room"
    finally:
        listener.close()


def test_missing_room_sends_missing():
    listener = Listener(999999999)
    try:
        assert listener.wait_for("missing") == {"topic": "room", "type": "missing"}
    finally:
        listener.close()
