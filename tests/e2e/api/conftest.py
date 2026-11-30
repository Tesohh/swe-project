"""E2E setup: clients for real users of the full stack, through the caddy gateway.

Start the stack first (see tests/e2e/run.sh). BASE_URL points the tests at another gateway.
Each test makes its own users and rooms, so the tests need no database reset.
"""

import os
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOKEN_COOKIE = "jwt-token"
PASSWORD = "e2e-password"
STARTUP_SECONDS = 180
# a song request downloads the file, so it can take long
TIMEOUT = httpx.Timeout(60.0, connect=5.0)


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


class User:
    """A signed up and logged in user, with an httpx client that sends its token."""

    def __init__(self, name: str, client: httpx.Client):
        self.name = name
        self.client = client
        self.id: int = client.get("/api/auth/me").raise_for_status().json()["id"]

    # short names for the calls the tests make often

    def create_room(self, name: str | None = None, **body) -> int:
        response = self.client.post("/api/room/create", json={"name": name or unique("room"), **body})
        assert response.status_code == 201, response.text
        return response.json()["room_id"]

    def request(self, room_id: int, n: int) -> httpx.Response:
        return self.client.post(f"/api/room/{room_id}/queue/request", json={"query": media_url(n)})

    def request_ok(self, room_id: int, n: int) -> dict:
        response = self.request(room_id, n)
        assert response.status_code == 201, response.text
        return response.json()["entry"]

    def accept(self, room_id: int, entry_id: int) -> dict:
        response = self.client.put(f"/api/room/{room_id}/queue/temp_accept/{entry_id}")
        assert response.status_code == 200, response.text
        return response.json()["entry"]

    def queue(self, room_id: int) -> dict:
        response = self.client.get(f"/api/room/{room_id}/queue")
        assert response.status_code == 200, response.text
        return response.json()


def anonymous() -> httpx.Client:
    # trust_env=False: the stack is local, so a proxy from the environment must not get the requests
    return httpx.Client(base_url=BASE_URL, timeout=TIMEOUT, trust_env=False)


def signup(name: str, password: str = PASSWORD) -> httpx.Response:
    with anonymous() as client:
        return client.post("/api/auth/signup", json={"username": name, "password": password})


def login(name: str, password: str = PASSWORD) -> httpx.Client:
    """Client that sends the token cookie of name.

    The cookie is Secure, so httpx does not send it back over http. The client sets it by hand.
    """
    client = anonymous()
    response = client.post("/api/auth/token", data={"username": name, "password": password})
    assert response.status_code == 200, response.text
    token = response.cookies.get(TOKEN_COOKIE)
    assert token, "login did not set the token cookie"
    client.headers["Cookie"] = f"{TOKEN_COOKIE}={token}"
    return client


@pytest.fixture
def make_user() -> Iterator:
    """make_user() signs up and logs in a new user."""
    clients: list[httpx.Client] = []

    def _make(prefix: str = "user") -> User:
        name = unique(prefix)
        response = signup(name)
        assert response.status_code == 200, response.text
        client = login(name)
        clients.append(client)
        return User(name, client)

    yield _make
    for client in clients:
        client.close()


@pytest.fixture
def host(make_user) -> User:
    return make_user("host")


@pytest.fixture
def guest(make_user) -> User:
    return make_user("guest")
