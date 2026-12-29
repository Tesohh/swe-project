# Project summary
- this is a shared music queue app so people can vote on what plays (for live events, bars, beaches, public places)
- the queue is manually moderated (no ai model for the moment)
- runs on docker-compose: `caddy` (api gateway), `frontend`, the services below, `postgres`, `adminer`
- `frontend` is a `sveltekit` app with two clients:
  - user client to add/share songs
  - player client to manage the queue and show info
- the backend is split into `fastapi` python services, one per bounded context (see `documentation/concept-map.typ`). Each service has its own dir, `pyproject.toml` (`uv`), Dockerfile and its own `postgres` container:
  - `common`: library (not a service) with the JWT check, password hashing and the HTTP client for service-to-service calls
  - `auth`: users and login (jwt cookie). Postgres `postgres-auth`
  - `songs`: song catalog, downloads/strips songs with `yt-dlp`, streams audio. Postgres `postgres-songs` (`pgvector` image, for the tagger embeddings)
    - each new song is tagged one time by `inference`. The result is a `TaggerResult` row (`songs/src/models.py`), `Song.tagger_result_id` is null until then. Other services get the embeddings from `/internal/songs/embeddings`
    - `songs/src/urls.py` checks each url before `yt-dlp` gets it: YouTube hosts only. `SONG_EXTRA_HOSTS` (comma list) adds hosts, only for tests
    - `query` of a request is a url or search terms (maximum `MAX_QUERY_LENGTH` in `common/schemas.py`). `search_terms` (`songs/src/urls.py`) decides, and its docstring has the rule. A text that looks like a url must pass the url checks and never becomes a search
    - search terms (`_song_from_search` in `songs/src/download.py`) use the first YouTube result that passes the limits. Always put the fixed `ytsearch<n>:` prefix before the text, and allow only the `youtube:search` extractor (`GET /api/song/search` also needs `youtube`). A bot check or a network error is not "no result"
    - one song row per video: `source_of` (`songs/src/urls.py`) gives the identity of a url, `source` + `source_id` (unique). `source_url` is the standard url form, `found_by` is what the guest typed. For another host the url is the id
    - `queues` adds a song in two calls: `POST /internal/songs/metadata` checks the metadata and saves the row, `POST /internal/songs/{song_id}/download` downloads and tags it
    - never delete a song row after a failed download. Queue entries refer to it, and `queues` answers 502 for the full queue if a song is missing. A later request uses the row again
    - the lock of a song (`_song_lock`, in the process) covers the download. A parallel request waits for it
    - `songs/src/download.py` limits a song to 30 minutes and 200 MB, and refuses streams, playlists and clips (422). A search skips such a result. The checks run on the metadata, during the download and on the file. A guest sees the detail of a 422, so do not put internal data in it
    - open `yt-dlp` only with `open_ydl` (`songs/src/ytdlp.py`). It adds the optional YouTube cookies from `YTDLP_COOKIES_FILE` (see `README.md`). Never log or return cookie data
  - `queues`: rooms, queues, votes, and `sse` (live updates, not websocket). Postgres `postgres-queues`
    - requests and votes come from guests with no account, identified by the `guest-session` cookie (`queues/src/guest.py`). Host actions need the auth JWT
    - a request asks `/internal/songs/lookup` first, so a banned song is refused before the metadata call. `request_entry` checks the ban again and writes the entry and the vote in the room lock. The route does not wait for the download
    - a guest can have `MAX_OPEN_REQUESTS` (`queues/src/queue/order.py`) open entries in one room: `downloading`, `requested` or `queued`, with the guest as `added_by`. The host has no limit. A request that only votes always works
      - `check_request` checks the ban first, then the limit. It runs before the metadata call only if the lookup knows the song, and always in the room lock. A song with no known id can be in the queue too, so do not refuse it before the metadata call
    - states of an entry (`queues/src/models.py`): `downloading` -> `queued`, `requested` or `rejected`, then `playing`, `paused` and `played`. `downloading` and `requested` entries are in `pending` and have no position
    - `queues/src/queue/downloads.py` runs one task per `downloading` entry (4 parallel downloads). A task holds no database connection during the download, and writes the result in the room lock, only if the entry is still `downloading`. The service starts the tasks again after a restart. Run only one process of `queues`
    - `audio_gate` (`queues/src/queue/gate.py`) decides the next state from the tagger result: `good` -> `queued`, `not_music` -> `rejected`, no result -> `requested` (the host accepts with `temp_accept`)
    - `added_by` is the session cookie of a guest. Show it only to that guest. Only the guest who requested a song sees its `rejected` entry and the `reject_reason`
    - each state change sends a live event. The docstring of `stream_room_events` lists all events
    - a room with a password needs access (`queues/src/access.py`). `POST /api/room/{room_id}/join` checks the password and sets the signed `room-access-<room_id>` cookie. Add `dependencies=[NeedsRoomAccess]` to each new guest route of a room. A password change makes old cookies invalid and ends open guest streams
  - `inference`: the audio tagger (torch), called by `songs`. torch is CPU-only by default. For GPU use extra `cuda` (`uv sync --extra cuda`, docker `--build-arg TORCH_VARIANT=cuda`)
  - `decision` (`llama.cpp`) comes later
- `caddy` is the only gateway: the frontend talks to `/api/auth`, `/api/song`, `/api/room`. Services call each other directly (e.g. `http://songs:8000`), never through `caddy`
- a service never reads the postgres of another service. It keeps ids and asks the other service over HTTP (`/internal/...` routes, which `caddy` does not route)
- there is one `postgres` container per service (`postgres-auth`, `postgres-songs`, `postgres-queues`), each with its own volume. `adminer` can open all three
  - schema changes use `alembic` migrations (`<service>/src/migrations/versions`), run by `migrate()` at service start. After a model change, add a migration with the commands in `README.md` ("Add a migration"): `uv run alembic revision --autogenerate -m "<name>" --rev-id <next number>`, with the numbers `0001`, `0002` and so on
    - review the file. It must not import runtime model code. Write changes of check constraints and partial index conditions by hand, because autogenerate does not find them
    - never change a migration that is on `main`. `<service>/tests/test_migrations.py` compares the migrated database with the models
    - the unit tests run on the migrated schema, and each test starts with empty tables. A test that changes the schema must use the `empty_engine` fixture
- qr code system to join a room/queue

# Frontend
- The project uses `shadcn-svelte` for frontend components
- `shadcn` is a component library where you only add what you need
- `shadcn` components are added via the `pnpm dlx shadcn-svelte@latest add <component name> -y`
- Before writing a custom component, always try looking in the `shadcn-svelte` docs if there is something already made
    - if not, build upon `shadcn-svelte` components if possible

# Backend
- The services are built on `fastapi` and `sqlmodel`
- The dbms is `postgres` which always runs as a docker container
- The services use `uv` as the package manager (one `uv.lock` per service), never try to do things via `pip` directly
- Python services build with the repo root as docker context, because they install `./common`
- Shared code goes into `common`. Do not import one service from another

# Tests
- Unit tests are in `<service>/tests`, the other services are mocked with `respx`. Run them with `uv run pytest` in the service dir
- E2E tests are in `tests/e2e`. They run the full stack (`docker-compose.yml` + `tests/e2e/docker-compose.e2e.yml`, project `swe-e2e`) and test through `caddy` at `http://localhost:8080`
  - run them with `./tests/e2e/run.sh` (both suites), `./tests/e2e/run.sh api` or `./tests/e2e/run.sh ui`. `KEEP=1` keeps the stack up
  - `tests/e2e/api` is a `uv` project (pytest + httpx), `tests/e2e/ui` is Playwright
  - when an API route or a page flow changes, update the e2e tests in the same change
  - songs come from the `media` container (`http://media/tone-<n>.mp3`), never from YouTube. `inference` does not run, so a song ends as `requested`. `request_ok` waits for the end of the download
  - the auth, guest and room access cookies are `Secure`, so the API test client sends them by hand (`Client` in `tests/e2e/api/conftest.py`). A request with no auth cookie gets 403, not 401
  - a guest can have 3 open requests in one room. For more songs, use more guests or the host
  - each test makes its own users and rooms with unique names. There is no database reset between tests
- Load tests are in `tests/load` (Locust). Run: `docker compose -f tests/load/docker-compose.yml up`. They target the local stack by default. `TARGET_HOST` and `CONFIRM_PROD=yes` select another server. See `tests/load/README.md`
  - when an API route used in a load flow changes, update `tests/load/users.py` in the same change
