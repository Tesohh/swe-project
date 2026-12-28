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

# Song download settings

Environment variables of the `songs` service:

| Variable | Default | Meaning |
|---|---|---|
| `SONG_EXTRA_HOSTS` | empty | comma list of hosts that are accepted in addition to YouTube. Only for tests, do not set it in production |
| `YTDLP_COOKIES_FILE` | empty | path of a cookies file for `yt-dlp`. With no variable or no file, `yt-dlp` uses no cookies |

A song can have a maximum of 30 minutes and 200 MB. Live streams, planned streams and playlists are refused.

## YouTube cookies

YouTube can refuse the server with "Sign in to confirm you're not a bot". Then the app shows "YouTube asks for a bot check". Cookies of a YouTube account can prevent this.

Export the file:

1. Make a separate YouTube account for the server. Do not use a personal account: YouTube can block an account that `yt-dlp` uses, and the file gives full access to the account
2. Open a private browser window and log in to YouTube with that account
3. In the same tab, open `https://www.youtube.com/robots.txt`. Keep no other YouTube tab open in this window
4. Export the cookies of `youtube.com` in Netscape format to `cookies.txt`, with a browser extension that you trust
5. Close the private window immediately and do not use that session again. If not, YouTube changes the cookies and the file stops working

See also the [yt-dlp instructions](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies).

Install the file:

- Local stack: save it as `.data/cookies/cookies.txt`. `docker-compose.yml` already mounts this directory
- Server: its compose file is not in this repository. Copy the file to a directory on the server, permit only the owner to read it (`chmod 600`), and add this to the `songs` service:

```yaml
services:
    songs:
        volumes:
            - /srv/swe-secrets/ytdlp:/run/ytdlp-cookies:ro
        environment:
            - YTDLP_COOKIES_FILE=/run/ytdlp-cookies/cookies.txt
```

- Mount the directory, not the file. Then a missing file does not stop the start, and a new file works with no restart
- The mount can be read-only. Each `yt-dlp` call uses its own copy in memory and never changes the file
- If the message comes back, export a new file and replace the old one
- Never commit the file and never send it to other people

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

# Database migrations

`auth`, `songs` and `queues` each have their own `alembic` history in `<service>/src/migrations/versions`.
A service runs `alembic upgrade head` on its own database when it starts.

Create a migration after you change `<service>/src/models.py`:

```sh
cd <service>
DATABASE_URL=postgresql://root:root@localhost:5432/<db> uv run alembic revision --autogenerate -m "message"
```

The database must be at `head` first. Check the generated file, then commit it.

Run migrations by hand (docker-compose does this at startup):

```sh
docker compose exec <service> python -c "import src.db; src.db.migrate()"
```

Or from a service dir with `DATABASE_URL` set: `uv run alembic upgrade head`.

A database made before migrations existed has the tables but no history.
Remove its volume (`docker compose down -v`), or run `uv run alembic stamp 0001` once.
