"""Shared rooms that exist during the whole run: one host per room, with accepted songs.

The first room is the hot room. Guests choose it with probability HOT_ROOM_SHARE.
"""

import random
from dataclasses import dataclass, field

from lib import config
from lib.client import Api


@dataclass
class PoolRoom:
    id: int
    host: Api
    entry_ids: list[int] = field(default_factory=list)
    song_ids: list[int] = field(default_factory=list)


rooms: list[PoolRoom] = []


def setup() -> None:
    for _ in range(config.POOL_ROOMS):
        host = Api.plain()
        host.sign_in()
        room = PoolRoom(id=host.create_room(), host=host)
        for url in config.SONG_URLS[: config.POOL_QUEUE_SIZE]:
            entry = host.request_song(room.id, url).json()["entry"]
            state = host.add_to_order(room.id, entry["id"])
            if state not in ("requested", "queued"):
                raise RuntimeError(f"{url} did not enter the queue: {state}")
            room.entry_ids.append(entry["id"])
            room.song_ids.append(entry["song_id"])
        rooms.append(room)


def teardown() -> None:
    for room in rooms:
        for action in (lambda r=room: r.host.delete_room(r.id), room.host.delete_account):
            try:
                action()
            except RuntimeError as err:
                print(f"teardown: {err}")
    rooms.clear()


def pick_room() -> PoolRoom:
    if len(rooms) > 1 and random.random() >= config.HOT_ROOM_SHARE:
        return random.choice(rooms[1:])
    return rooms[0]
