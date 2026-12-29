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
- Queue system with an automatic check of each song. The host can accept a song that the check rejected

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

A song can have a maximum of 30 minutes and 200 MB. Live streams, planned streams, playlists and clips are refused.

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

# Decision model

The `decision` container runs a decision model (Kev 4B, with `llama.cpp`). It answers one question for each requested song: does the song break a music rule in the description of the room? A song that breaks a rule is rejected, and the host can accept it by hand.

- The model is asked only for songs with a good tagger result, in rooms with a description. Songs that the host requests are not checked
- The model gets the title, the artist, the tagger result and the first 1000 characters of the description
- If the model is not available, a song is accepted and the log of `queues` shows "no decision"
- The first start downloads the model (3 GB) to the volume `decision_models`. Songs are accepted with no check during the download. Later starts use the file
- A description with no music rule should not reject songs, but the model is not always right: "Our room for the lunch break" rejects a metal song
- Known weak cases:
  - A description that names a type of music but gives no clear rule, for example "Jazz club", can accept other music too. "Only jazz" works better, but the German "Nur Jazz" accepts all music
  - "No rap please, everything else is welcome" can reject a metal song
  - "Only songs in German" can accept a song in another language
- On the CPU (4 threads) it needs about 5 GB of RAM: 2 GB for the process, and 3 GB for the model file, which the system can drop from memory when it needs the space. One answer takes about 2 seconds, or more for a long description. After 30 seconds the song is accepted

Variables of the local stack, in the shell or in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `DECISION_REPLICAS` | `1` | `0` does not start the container |
| `DECISION_BASE` | `http://decision:8080` | url of the model server, for `queues`. Empty = `queues` does not ask a model |
| `DECISION_API_KEY` | empty | key that `queues` sends and that the container then needs |
| `LLAMA_VARIANT` | `server` | variant of the `llama.cpp` image. `server` is for the CPU, `server-vulkan` and `server-cuda` are for a GPU |

On a machine with little RAM, turn the service off with these two lines in `.env`:

```sh
DECISION_REPLICAS=0
DECISION_BASE=
```

A GPU variant also needs access to the GPU (not tested with this stack). Add it in `docker-compose.override.yml`, for example for `server-vulkan`:

```yaml
services:
    decision:
        devices:
            - /dev/dri:/dev/dri
```

# Tests

- Unit tests: in `<service>/tests`, run with `uv run pytest` in the service dir. Other services are mocked
- End-to-end tests: in `tests/e2e`. They start the full stack with docker compose and check real behaviour through the `caddy` gateway
  - `tests/e2e/api`: pytest suite for auth, rooms, songs, queue, votes and live events (SSE)
  - `tests/e2e/ui`: Playwright suite for the main flows in the browser
  - songs come from a local `media` container (`tests/e2e/media`), so no internet is necessary. `inference` and `decision` do not run

Run both suites (the stack and its volumes are removed after):

```bash
./tests/e2e/run.sh
```

Run one suite with `./tests/e2e/run.sh api` or `./tests/e2e/run.sh ui`. Set `KEEP=1` to keep the stack up after the run.

- Load tests: in `tests/load` (Locust). They target the local stack by default and can target another server. See `tests/load/README.md`

# Database migrations

`auth`, `songs` and `queues` each have their own `alembic` history in `<service>/src/migrations/versions`.
A service upgrades its own database to the newest migration when it starts. No manual step is necessary.

## Add a migration

Do this after each change of `<service>/src/models.py`. The postgres containers of the stack publish no port, so use an empty, temporary database:

```sh
docker run --rm -d --name swe-migrations -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:55432:5432 pgvector/pgvector:pg16
until docker exec swe-migrations pg_isready -q -h localhost; do sleep 1; done
export DATABASE_URL=postgresql://postgres:postgres@localhost:55432/postgres

cd <service>
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "<name>" --rev-id <next number>
uvx ruff check --fix .

docker stop swe-migrations
```

- The numbers are `0001`, `0002` and so on, separate for each service
- Use a new temporary database for each service
- Read the new file before you commit it. `alembic` does not find changes of check constraints or of the condition of a partial index. Write these by hand
- `uv run pytest` compares the migrated database with the models, and also finds these changes
- Do not change a migration that is on `main`. Add a new one

## Use alembic on the running stack

```sh
docker compose exec <service> uv run --no-sync alembic current
docker compose exec <service> uv run --no-sync alembic upgrade head
```

## Duplicate songs in an old database

`songs` migration `0003` permits one row per video. If the database has two rows of the same video, the service stops with the message "Song ids with the same video" and changes nothing.
Reset the databases as below, or remove the duplicate rows by hand. The queues and bans in `postgres-queues` use the song ids.

## Reset an old database

A database from before the migrations has tables but no history. The service then stops with the message "The database has tables but no migration history".
Reset all three databases and the song files together. The file names are database ids, so old files would match new songs.

**This deletes all users, rooms, queues and songs.**

Local stack:

```sh
docker compose down
# remove the files in .data/songs. The container does it, because the files can belong to root
docker compose run --rm --no-deps songs find /srv/songs/songs -mindepth 1 -delete
# <project> is the name of the repository directory by default, see `docker volume ls`
docker volume rm <project>_postgres_auth_data <project>_postgres_songs_data <project>_postgres_queues_data
docker compose up -d --build
```

Server: its compose file is not in this repository. Do the same steps with its volume names and its song directory:

1. Stop the stack
2. Remove all files in the directory that is mounted at `/srv/songs/songs`
3. Remove the volumes of `postgres-auth`, `postgres-songs` and `postgres-queues`
4. Set a new `JWT_SECRET_KEY`. A login token contains the user id and is valid for 2 hours, so an old token would match a new user
5. Start the stack with the new images
