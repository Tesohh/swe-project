"""E2E setup: clients for real users of the full stack, through the caddy gateway.

Start the stack first (see tests/e2e/run.sh). BASE_URL points the tests at another gateway.
Each test makes its own users and rooms, so the tests need no database reset.
"""

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from queue import Empty, Queue

import httpx
import pytest
from httpx_sse import connect_sse

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOKEN_COOKIE = "jwt-token"
GUEST_COOKIE = "guest-session"
ROOM_ACCESS_PREFIX = "room-access-"
PASSWORD = "e2e-password"
STARTUP_SECONDS = 180
# a song request reads the metadata of the song, so it can take long
TIMEOUT = httpx.Timeout(60.0, connect=5.0)
DOWNLOAD_SECONDS = 60


def media_url(n: int) -> str:
    """Url of an audio file that the media container serves. tone-1 to tone-3 exist."""
    return f"http://media/tone-{n}.mp3"


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@pytest.fixture(scope="session", autouse=True)
def stack_ready() -> None:
    """Waits until caddy routes to auth, songs and queues."""
    probes = ["/api/auth/me", "/api/room/mine", "/api/song/info/0"]
    deadline = time.monotonic() + STARTUP_SECONDS
    last = ""
    while time.monotonic() < deadline:
        try:
            codes = [httpx.get(BASE_URL + path, timeout=5, trust_env=False).status_code for path in probes]
            # 403 and 404 come from the services, 502 from caddy while a service starts
            if all(code in (403, 404) for code in codes):
                return
            last = str(codes)
        except httpx.HTTPError as err:
            last = repr(err)
        time.sleep(2)
    pytest.fail(f"stack not ready after {STARTUP_SECONDS}s: {last}")


class Client:
    """A browser-like caller: an httpx client that keeps the auth, guest and room access cookies.

    The cookies are Secure, so httpx does not send them back over http. The client sends them by hand.
    """

    def __init__(self):
        self.cookies: dict[str, str] = {}
        self.client = anonymous()
        self.client.event_hooks["response"].append(self._keep_cookies)

    def _keep_cookies(self, response: httpx.Response) -> None:
        for name, value in response.cookies.items():
            if value and (name in (TOKEN_COOKIE, GUEST_COOKIE) or name.startswith(ROOM_ACCESS_PREFIX)):
                self.cookies[name] = value
        self.client.headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    @property
    def guest_id(self) -> str | None:
        """Guest session id that the queues service gave this caller."""
        return self.cookies.get(GUEST_COOKIE)

    # short names for the calls the tests make often

    def request(self, room_id: int, n: int) -> httpx.Response:
        return self.client.post(f"/api/room/{room_id}/queue/request", json={"query": media_url(n)})

    def request_ok(self, room_id: int, n: int) -> dict:
        """Requests a song and waits for the end of its download. inference does not run, so a new entry is then requested."""
        response = self.request(room_id, n)
        assert response.status_code == 201, response.text
        return self.wait_downloaded(room_id, response.json()["entry"]["id"])

    def wait_downloaded(self, room_id: int, entry_id: int) -> dict:
        """The entry, when it is not downloading. A rejected entry shows only if this caller requested it."""
        deadline = time.monotonic() + DOWNLOAD_SECONDS
        while time.monotonic() < deadline:
            queue = self.queue(room_id)
            entry = next(e for e in queue["order"] + queue["pending"] + queue["rejected"] if e["id"] == entry_id)
            if entry["state"] != "downloading":
                return entry
            time.sleep(0.1)
        raise AssertionError(f"entry {entry_id} still downloads after {DOWNLOAD_SECONDS}s")

    def vote(self, room_id: int, entry_id: int, direction: str = "up") -> httpx.Response:
        return self.client.put(f"/api/room/{room_id}/queue/vote/{entry_id}", params={"direction": direction})

    def join(self, room_id: int, password: str) -> httpx.Response:
        return self.client.post(f"/api/room/{room_id}/join", json={"password": password})

    def queue(self, room_id: int) -> dict:
        response = self.client.get(f"/api/room/{room_id}/queue")
        assert response.status_code == 200, response.text
        return response.json()


class User(Client):
    """A signed up and logged in user, who can host rooms."""

    def __init__(self, name: str, password: str = PASSWORD):
        super().__init__()
        self.name = name
        response = self.client.post("/api/auth/token", data={"username": name, "password": password})
        assert response.status_code == 200, response.text
        assert TOKEN_COOKIE in self.cookies, "login did not set the token cookie"
        self.id: int = self.client.get("/api/auth/me").raise_for_status().json()["id"]

    def create_room(self, name: str | None = None, **body) -> int:
        response = self.client.post("/api/room/create", json={"name": name or unique("room"), **body})
        assert response.status_code == 201, response.text
        return response.json()["room_id"]

    def accept(self, room_id: int, entry_id: int) -> dict:
        response = self.client.put(f"/api/room/{room_id}/queue/temp_accept/{entry_id}")
        assert response.status_code == 200, response.text
        return response.json()["entry"]


def anonymous() -> httpx.Client:
    # trust_env=False: the stack is local, so a proxy from the environment must not get the requests
    return httpx.Client(base_url=BASE_URL, timeout=TIMEOUT, trust_env=False)


def signup(name: str, password: str = PASSWORD) -> httpx.Response:
    with anonymous() as client:
        return client.post("/api/auth/signup", json={"username": name, "password": password})


def login(name: str, password: str = PASSWORD) -> httpx.Response:
    with anonymous() as client:
        return client.post("/api/auth/token", data={"username": name, "password": password})


def order_ids(queue: dict) -> list[int]:
    return [e["id"] for e in queue["order"]]


def queued_room(host: User, guest: Client, songs: list[int]) -> tuple[int, list[int]]:
    """Room of host with songs requested by guest and accepted into the order."""
    room_id = host.create_room()
    ids = [host.accept(room_id, guest.request_ok(room_id, n)["id"])["id"] for n in songs]
    return room_id, ids


WAIT_SECONDS = 10


class Listener:
    """Reads the SSE stream of a room in a thread and keeps the events it gets."""

    def __init__(self, room_id: int, caller: Client | None = None):
        self.events: Queue[dict] = Queue()
        self._client = httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(5.0, read=None), trust_env=False)
        if caller is not None:
            self._client.headers["Cookie"] = caller.client.headers["Cookie"]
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
            except Empty:
                continue
            if event["type"] == kind:
                return event
        raise AssertionError(f"no {kind} event in {WAIT_SECONDS}s")

    def drain(self, seconds: float = 1.0) -> list[dict]:
        """Events that arrive in the next seconds."""
        time.sleep(seconds)
        found = []
        while not self.events.empty():
            found.append(self.events.get_nowait())
        return found

    def close(self) -> None:
        self._client.close()


@pytest.fixture
def listen() -> Iterator:
    """listen(room_id, caller) opens the SSE stream of a room, with the cookies of caller if given. The fixture closes it."""
    listeners: list[Listener] = []

    def _listen(room_id: int, caller: Client | None = None) -> Listener:
        listener = Listener(room_id, caller)
        listeners.append(listener)
        return listener

    yield _listen
    for listener in listeners:
        listener.close()


@pytest.fixture
def make_user() -> Iterator:
    """make_user() signs up and logs in a new user."""
    callers: list[Client] = []

    def _make(prefix: str = "user") -> User:
        name = unique(prefix)
        response = signup(name)
        assert response.status_code == 200, response.text
        user = User(name)
        callers.append(user)
        return user

    yield _make
    for caller in callers:
        caller.client.close()


@pytest.fixture
def make_guest() -> Iterator:
    """make_guest() is a new caller with no account, as a phone that scans the QR code."""
    callers: list[Client] = []

    def _make() -> Client:
        caller = Client()
        callers.append(caller)
        return caller

    yield _make
    for caller in callers:
        caller.client.close()


@pytest.fixture
def host(make_user) -> User:
    return make_user("host")


@pytest.fixture
def guest(make_guest) -> Client:
    return make_guest()


@pytest.fixture
def download(make_user, make_guest) -> Callable[[int], dict]:
    """download(n) is the song row of media_url(n), from a request in a room of another host."""

    def _download(n: int) -> dict:
        room_id = make_user("downloader").create_room()
        return make_guest().request_ok(room_id, n)["song"]

    return _download
