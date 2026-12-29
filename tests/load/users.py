"""Locust user classes. Each one is a flow of the e2e suite, with many callers."""

import random

from locust import HttpUser, between, task

from lib import config, pool, sse
from lib.client import Api, unique


class LoadUser(HttpUser):
    """Base of all user classes: sends every request to the target host."""

    abstract = True
    host = config.TARGET_HOST


class GuestVoter(LoadUser):
    """A phone that scanned the QR code: looks at the queue, requests songs, votes."""

    weight = 10
    wait_time = between(1, 5)

    def on_start(self) -> None:
        self.api = Api(self.client)
        self.room = pool.pick_room()
        self.entry_ids: list[int] = list(self.room.entry_ids)
        self.api.call("GET", f"/api/room/{self.room.id}", name="/api/room/[id]")

    @task(5)
    def view_queue(self) -> None:
        response = self.api.call("GET", f"/api/room/{self.room.id}/queue", name="/api/room/[id]/queue")
        if response.ok:
            queue = response.json()
            self.entry_ids = [entry["id"] for entry in queue["order"] + queue["pending"]] or self.entry_ids

    @task(2)
    def request_song(self) -> None:
        url = random.choice(config.SONG_URLS)
        # 409: the guest is at the limit of open requests. This needs more SONG_URLS than POOL_QUEUE_SIZE
        response = self.api.request_song(self.room.id, url, ok=(201, 409))
        if response.status_code == 201:
            self.entry_ids.append(response.json()["entry"]["id"])

    @task(4)
    def vote(self) -> None:
        entry_id = random.choice(self.entry_ids)
        sse.note_vote(self.room.id, entry_id)
        self.api.call(
            "PUT",
            f"/api/room/{self.room.id}/queue/vote/{entry_id}",
            name="/api/room/[id]/queue/vote/[id] (PUT)",
            params={"direction": random.choice(["up", "up", "down"])},
        )

    @task(1)
    def unvote(self) -> None:
        entry_id = random.choice(self.entry_ids)
        self.api.call("DELETE", f"/api/room/{self.room.id}/queue/vote/{entry_id}", name="/api/room/[id]/queue/vote/[id] (DELETE)")


class ScreenViewer(LoadUser):
    """A player screen or a phone with the live page open. Holds one SSE stream."""

    weight = 5
    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.api = Api(self.client)
        self.room = pool.pick_room()

    @task
    def watch(self) -> None:
        sse.listen(self.api, self.room.id, config.SSE_HOLD_SECONDS)


class Host(LoadUser):
    """A host with an own room: requests and accepts songs, runs the player, bans, deletes."""

    weight = 2
    wait_time = between(2, 6)

    def on_start(self) -> None:
        self.api = Api(self.client)
        self.api.sign_in()

    def on_stop(self) -> None:
        self.api.delete_account()

    @task
    def session(self) -> None:
        room_id = self.api.create_room()
        api = self.api
        base = f"/api/room/{room_id}/queue"
        entries = [api.request_song(room_id, url).json()["entry"] for url in config.SONG_URLS[:3]]
        for entry in entries:
            api.add_to_order(room_id, entry["id"])

        api.call("GET", base, name="/api/room/[id]/queue")
        api.call("PUT", f"{base}/next", name="/api/room/[id]/queue/next", ok=(200, 409))
        api.call("PUT", f"{base}/toggle", name="/api/room/[id]/queue/toggle", ok=(200, 409))
        api.call("PUT", f"{base}/toggle", name="/api/room/[id]/queue/toggle", ok=(200, 409))
        api.call("PUT", f"{base}/move/{entries[-1]['id']}", name="/api/room/[id]/queue/move/[id]", ok=(200, 409), json={"position": 0})
        api.call("PUT", f"{base}/ban/{entries[0]['song_id']}", name="/api/room/[id]/queue/ban/[id] (PUT)")
        api.call("DELETE", f"{base}/ban/{entries[0]['song_id']}", name="/api/room/[id]/queue/ban/[id] (DELETE)")
        api.call("DELETE", f"{base}/item/{entries[-1]['id']}", name="/api/room/[id]/queue/item/[id]", ok=(200, 404))
        api.call("PUT", f"{base}/next", name="/api/room/[id]/queue/next", ok=(200, 409))
        api.delete_room(room_id)


class Player(LoadUser):
    """The player client: reads song info and streams audio, whole and with Range."""

    weight = 3
    wait_time = between(1, 4)

    def on_start(self) -> None:
        self.api = Api(self.client)
        self.song_ids = [song_id for room in pool.rooms for song_id in room.song_ids]

    @task(2)
    def info(self) -> None:
        self.api.call("GET", f"/api/song/info/{random.choice(self.song_ids)}", name="/api/song/info/[id]")

    @task(2)
    def stream_whole(self) -> None:
        self.api.call("GET", f"/api/song/stream/{random.choice(self.song_ids)}", name="/api/song/stream/[id]")

    @task(1)
    def stream_range(self) -> None:
        self.api.call(
            "GET",
            f"/api/song/stream/{random.choice(self.song_ids)}",
            name="/api/song/stream/[id] (Range)",
            ok=(206,),
            headers={"Range": "bytes=0-99999"},
        )


class AuthBurst(LoadUser):
    """Signup and login. bcrypt makes these calls use much CPU."""

    weight = 1
    wait_time = between(1, 3)

    @task
    def account(self) -> None:
        api = Api(self.client)
        name = unique("auth")
        api.signup(name)
        api.login(name)
        api.call("GET", "/api/auth/me")
        api.call("POST", "/api/auth/logout")
        api.login(name)
        api.delete_account()
