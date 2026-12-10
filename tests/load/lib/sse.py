"""SSE reader for a room, and the vote to event latency metric."""

import json
import time

from locust import events

from lib.client import Api

MAX_LATENCY_SECONDS = 5

# (room id, entry id) -> time of the last vote that a guest sent
votes_sent: dict[tuple[int, int], float] = {}


def note_vote(room_id: int, entry_id: int) -> None:
    votes_sent[(room_id, entry_id)] = time.perf_counter()


def report(name: str, started: float, exception: Exception | None = None, length: int = 0) -> None:
    events.request.fire(
        request_type="SSE",
        name=name,
        response_time=(time.perf_counter() - started) * 1000,
        response_length=length,
        exception=exception,
        context={},
    )


def listen(api: Api, room_id: int, hold_seconds: float) -> None:
    """Reads the event stream of a room for hold_seconds. Each voted event gives one latency sample."""
    path = f"/api/room/{room_id}/events"
    deadline = time.monotonic() + hold_seconds
    with api.http.get(path, name="/api/room/[id]/events (connect)", stream=True, timeout=(10, 60), catch_response=True) as response:
        if response.status_code != 200:
            response.failure(f"status {response.status_code}")
            return
        response.success()
        try:
            for line in response.iter_lines(decode_unicode=True):
                if time.monotonic() > deadline:
                    break
                if not line or not line.startswith("data:"):
                    continue
                event = json.loads(line[len("data:") :])
                if event.get("type") == "missing":
                    break
                if event.get("type") == "voted":
                    sent = votes_sent.get((room_id, event["entry_id"]))
                    # an old send time belongs to an earlier vote, so the sample would be wrong
                    if sent is not None and time.perf_counter() - sent < MAX_LATENCY_SECONDS:
                        report("vote -> voted event", sent)
        finally:
            response.close()
