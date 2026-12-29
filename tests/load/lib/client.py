"""HTTP caller that keeps the auth and guest cookies by hand.

Both cookies are Secure, so a normal cookie jar does not send them back over http.
The same code works for a Locust user (stats on) and for the setup code (plain requests, stats off).
"""

import time
import uuid
from http.cookiejar import DefaultCookiePolicy

import requests

from lib import config

TIMEOUT = (10, 60)
DOWNLOAD_SECONDS = 120


def unique(prefix: str) -> str:
    return f"{config.PREFIX}-{prefix}-{uuid.uuid4().hex[:10]}"


class Api:
    def __init__(self, session: requests.Session, base: str = "", stats: bool = True):
        self.http = session
        self.base = base
        self.stats = stats
        self.cookies: dict[str, str] = {}
        self.user_id: int | None = None
        # the cookies are kept in self.cookies, so the jar of the session stays empty
        self.http.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        if config.host_header():
            self.http.headers["Host"] = config.host_header()

    @classmethod
    def plain(cls) -> "Api":
        return cls(requests.Session(), base=config.TARGET_HOST, stats=False)

    def call(self, method: str, path: str, name: str | None = None, ok: tuple[int, ...] = (200,), **kwargs) -> requests.Response:
        """Sends a request and gives the response. A status outside ok counts as a failure in the stats."""
        headers = kwargs.pop("headers", {})
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in self.cookies.items())
        if not self.stats:
            response = self.http.request(method, self.base + path, headers=headers, timeout=TIMEOUT, **kwargs)
            self._keep_cookies(response)
            if response.status_code not in ok:
                raise RuntimeError(f"{method} {path} gave {response.status_code}: {response.text[:200]}")
            return response

        with self.http.request(method, path, name=name or path, headers=headers, timeout=TIMEOUT, catch_response=True, **kwargs) as response:
            self._keep_cookies(response)
            if response.status_code in ok:
                response.success()
            else:
                response.failure(f"status {response.status_code}: {response.text[:100]}")
            return response

    def _keep_cookies(self, response: requests.Response) -> None:
        for key in (config.TOKEN_COOKIE, config.GUEST_COOKIE):
            value = response.cookies.get(key)
            if value:
                self.cookies[key] = value

    # auth

    def signup(self, name: str) -> requests.Response:
        return self.call("POST", "/api/auth/signup", json={"username": name, "password": config.PASSWORD})

    def login(self, name: str) -> requests.Response:
        return self.call("POST", "/api/auth/token", data={"username": name, "password": config.PASSWORD})

    def sign_in(self) -> str:
        """Makes a new account and logs in. Gives the user name."""
        name = unique("user")
        self.signup(name)
        self.login(name)
        self.user_id = self.call("GET", "/api/auth/me").json()["id"]
        return name

    def delete_account(self) -> None:
        self.call("POST", "/api/auth/delete")

    # rooms and queue

    def create_room(self) -> int:
        response = self.call("POST", "/api/room/create", ok=(201,), json={"name": unique("room")})
        return response.json()["room_id"]

    def delete_room(self, room_id: int) -> None:
        self.call("DELETE", f"/api/room/delete/{room_id}", name="/api/room/delete/[id]")

    def request_song(self, room_id: int, url: str, ok: tuple[int, ...] = (201,)) -> requests.Response:
        return self.call("POST", f"/api/room/{room_id}/queue/request", name="/api/room/[id]/queue/request", ok=ok, json={"query": url})

    def wait_downloaded(self, room_id: int, entry_id: int) -> str:
        """State of an entry after its download, or "gone" if it is not in the queue."""
        deadline = time.monotonic() + DOWNLOAD_SECONDS
        while time.monotonic() < deadline:
            response = self.call("GET", f"/api/room/{room_id}/queue", name="/api/room/[id]/queue (wait for download)")
            if response.ok:
                queue = response.json()
                states = {entry["id"]: entry["state"] for entry in queue["order"] + queue["pending"] + queue["rejected"]}
                state = states.get(entry_id, "gone")
                if state != "downloading":
                    return state
            time.sleep(0.5)
        return "downloading"

    def add_to_order(self, room_id: int, entry_id: int) -> str:
        """Waits for the download, and accepts the song if it has no tagger result. Gives the state before the accept."""
        state = self.wait_downloaded(room_id, entry_id)
        if state == "requested":
            self.accept(room_id, entry_id)
        return state

    def accept(self, room_id: int, entry_id: int) -> requests.Response:
        return self.call("PUT", f"/api/room/{room_id}/queue/temp_accept/{entry_id}", name="/api/room/[id]/queue/temp_accept/[id]")
