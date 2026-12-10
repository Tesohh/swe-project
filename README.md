# Who is this for / what problem it solves

This project helps to create a shared music queue
so that people can more "democratically" choose which music to listen to,
instead of leaving it up to the venue.

It is meant for

- live events
- bars
- beaches
- other public places

# MVP requirements

- `Sveltekit` Frontend
  - Basic user client (for sharing songs)
  - Basic player client (for managing queue and showing info)
- `fastapi` python server
  - for downloading/streaming songs with `yt-dl`
- QR Code system
- Manually moderated queue system (no AI model for now)

# Ideas for the future

- Spotify-style remote player, so that you can listen in on the queue from remote (eg. share a queue with a friend)

## AI model(s) / features

### Custom trained audio model

- Recognize genre of song to feed into the "smart shuffle" feature
- Filter songs by genre

### Decision model

- Pick best version of song (avoid music videos, concert recordings, intros... etc.)
- Resolve duplicates (even with similar songs)
- "Smart shuffle" (order the queue in a smart way to avoid too much repetition and keep things interesting)

# Tests

- Unit tests: in `<service>/tests`, run with `uv run pytest` in the service dir. Other services are mocked
- End-to-end tests: in `tests/e2e`. They start the full stack with docker compose and check real behaviour through the `caddy` gateway
  - `tests/e2e/api`: pytest suite for auth, rooms, songs, queue, votes and live events (SSE)
  - `tests/e2e/ui`: Playwright suite for the main flows in the browser
  - songs come from a local `media` container (`tests/e2e/media`), so no internet is necessary. `inference` does not run

Run both suites (the stack and its volumes are removed after):

```bash
./tests/e2e/run.sh
```

Run one suite with `./tests/e2e/run.sh api` or `./tests/e2e/run.sh ui`. Set `KEEP=1` to keep the stack up after the run.

- Load tests: in `tests/load` (Locust). They target the local stack by default and can target another server. See `tests/load/README.md`
