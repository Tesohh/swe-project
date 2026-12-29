"""Background tasks that download the requested songs. The audio gate then moves each entry to its next state.

All methods run on the event loop of the app.
"""

import asyncio
import logging
import time

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlmodel import Session

import src.db
from src.events import events
from src.queue.gate import Verdict, audio_gate
from src.queue.order import downloading_entries, finish_download
from src.songs import SongsUnreachable, download_song

log = logging.getLogger(__name__)

MAX_DOWNLOADS = 4  # parallel downloads of all rooms together
RETRY_SECONDS = 5.0
UNREACHABLE_SECONDS = 600.0  # a song is rejected when the songs service is not reachable for this time

DOWNLOAD_FAILED = "The download of the song failed. You can request it again"


async def _verdict(song_id: int) -> Verdict:
    """Downloads song_id and asks the gate. Waits while the songs service is not reachable, eg. at the start of the stack."""
    deadline = time.monotonic() + UNREACHABLE_SECONDS
    while True:
        try:
            return audio_gate(await download_song(song_id))
        except SongsUnreachable:
            if time.monotonic() >= deadline:
                return Verdict("rejected", DOWNLOAD_FAILED)
        except HTTPException as err:
            log.warning("download of song %s failed: %s %s", song_id, err.status_code, err.detail)
            # only a 422 has a text for the guest. Other errors can contain internal data
            is_public = err.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT and isinstance(err.detail, str)
            return Verdict("rejected", err.detail if is_public else DOWNLOAD_FAILED)
        await asyncio.sleep(RETRY_SECONDS)


def _save(room_id: int, entry_id: int, verdict: Verdict) -> None:
    """Writes verdict in an own session, and sends the event."""
    with Session(src.db.engine) as session:
        changed = finish_download(session, room_id, entry_id, verdict)
    if changed:
        events.publish(room_id, {"topic": "queue", "type": verdict.state, "entry_id": entry_id})


class Downloads:
    """The running tasks, one per downloading entry."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()  # the loop keeps only weak references
        self._slots = asyncio.Semaphore(MAX_DOWNLOADS)

    def open(self) -> None:
        """Starts a task for each downloading entry that the last run of the service left."""
        self._slots = asyncio.Semaphore(MAX_DOWNLOADS)  # a semaphore belongs to one loop
        with Session(src.db.engine) as session:
            waiting = downloading_entries(session)
        for room_id, entry_id, song_id in waiting:
            self.start(room_id, entry_id, song_id)
        if waiting:
            log.info("started %d downloads again", len(waiting))

    def start(self, room_id: int, entry_id: int, song_id: int) -> None:
        task = asyncio.create_task(self._run(room_id, entry_id, song_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Stops all tasks. Their entries stay downloading, so the next open starts them again."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, room_id: int, entry_id: int, song_id: int) -> None:
        try:
            async with self._slots:
                verdict = await _verdict(song_id)
        except Exception:
            log.exception("unexpected error in the download of song %s", song_id)
            verdict = Verdict("rejected", DOWNLOAD_FAILED)

        # repeats until the database has the result, so no entry stays downloading
        while True:
            try:
                await run_in_threadpool(_save, room_id, entry_id, verdict)
                return
            except (OperationalError, PoolTimeoutError) as err:
                log.warning("cannot save the result of entry %s: %s", entry_id, err)
            except Exception:
                log.exception("unexpected error in the result of entry %s", entry_id)
                verdict = Verdict("rejected", DOWNLOAD_FAILED)
            await asyncio.sleep(RETRY_SECONDS)


downloads = Downloads()
