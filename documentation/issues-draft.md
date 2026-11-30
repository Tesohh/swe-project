# Issue drafts

Bugs found while the test gaps were surveyed. Each one has an xfail test in the unit test PR (or the e2e PR). The test names come from the child sessions: see the PR description for the exact names.

## 1. queues: move in front of the playing entry makes `next` start the wrong track

- File: `queues/src/queue/order.py` (`move`, `play_next`)
- Steps:
  1. Queue 3 entries. Call `PUT /room/{id}/queue/next` (entry A plays at slot 0).
  2. Move entry C to position 0.
  3. Call `next`.
- Expected: the playing entry stays at slot 0 (or `move` to slot 0 is refused). `next` starts the entry after A.
- Actual: C goes to slot 0 in front of A. `play_next` takes `ids[1:]` as "ahead", so it treats C as the current track and starts A again.
- Fix idea: in `move`, clamp the index to 1 when an entry plays, or compute "ahead" from the position of the current entry.

## 2. queues: an empty room password is treated differently by create and edit

- File: `queues/src/room/router.py` (`create_room` uses `if body.password`, `edit_room` uses `is not None`)
- Steps: create a room with `password: ""`, then edit it with `password: ""`.
- Expected: same result for both. Probably `""` means "no password", which also gives a way to remove a password.
- Actual: after create the room is not protected. After edit the room is protected with the hash of `""`.
- Fix idea: in `edit_room`, set `password_hash = None` when the password is `""`.

## 3. common: `call` returns 500 when a 4xx body is a JSON list or string

- File: `common/src/common/http.py` (`call`, 4xx branch)
- Steps: the other service returns `400` with body `["x"]`.
- Expected: `HTTPException(400)` with the body as detail.
- Actual: `response.json().get(...)` raises `AttributeError`. It is not caught, so the caller returns 500.
- Fix idea: check `isinstance(body, dict)` before `.get`.

## 4. songs/inference: songs with `.aac` or `.opus` files never get tags

- Files: `songs/src/download.py` (`MEDIA_TYPES`), `inference/src/main.py` (`ALLOWED_MIME_TYPES`)
- Steps: download a song that yt-dlp saves as `.opus` or `.aac`.
- Expected: inference tags the song.
- Actual: songs sends `audio/opus` / `audio/aac`. Inference does not accept these types and returns 415. The song stays without tags.
- Fix idea: add `audio/opus` and `audio/aac` to `ALLOWED_MIME_TYPES` (ffmpeg can decode both), and add a contract test.

## 5. queues: `publish` raises when an SSE subscriber's event loop is closed

- File: `queues/src/events.py` (`Broadcaster.publish`)
- Steps: a subscriber registers from an event loop. The loop closes before the subscriber unsubscribes. A route then publishes an event for that room.
- Expected: the route succeeds. The dead subscriber is skipped or removed.
- Actual: `loop.call_soon_threadsafe` raises `RuntimeError`, so the route (e.g. a vote) returns 500.
- Fix idea: catch `RuntimeError` in `publish` and drop that subscriber.

## 6. songs: `/song/search` returns 500 on a yt-dlp error or a `None` entry

- File: `songs/src/router.py` (`search`)
- Steps: yt-dlp raises `DownloadError`, or returns `{"entries": [None, {...}]}`.
- Expected: 502 for a yt-dlp error. `None` entries are skipped.
- Actual: 500 in both cases (`DownloadError` is not caught, `None.get` raises `AttributeError`).
- Fix idea: wrap the yt-dlp call as `download.py` does, and filter out `None` entries.

## 7. songs: a file read error in the tagger makes the download fail

- File: `songs/src/tagger.py`
- Steps: the song file cannot be read (`Path.read_bytes` raises `OSError`) during tagging.
- Expected: the download succeeds and the song stays without tags, as for other tagger errors.
- Actual: `OSError` is not in the `except` tuple, so `/song/download` returns 500.
- Fix idea: add `OSError` to the caught exceptions.
