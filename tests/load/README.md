# Load tests (Locust)

Locust sends many callers through the `caddy` gateway. The flows come from `tests/e2e/api`.

| User class | What it does |
|---|---|
| `GuestVoter` | guest with no account: reads the queue, requests songs, votes and unvotes. A 409 for the limit of open requests is not a failure |
| `ScreenViewer` | holds an SSE stream. `vote -> voted event` is the latency from a vote to the event |
| `Host` | signs up, creates a room, requests songs and waits for each download (`GET queue`), accepts, next, toggle, move, ban, remove, deletes the room |
| `Player` | song info, whole stream, `Range` stream |
| `AuthBurst` | signup, login, logout, delete (bcrypt uses much CPU) |

At the start, the run makes `POOL_ROOMS` shared rooms with songs. The first room is the hot room: `HOT_ROOM_SHARE` of the guests join it. At the end, the run deletes its rooms and users.

## Run on the local stack

Start the stack with the e2e overlay, so the `media` container serves the songs:

```bash
docker compose -f docker-compose.yml -f tests/e2e/docker-compose.e2e.yml -p swe-e2e up -d --build --wait
```

The `songs` service accepts only YouTube urls by default. The overlay sets `SONG_EXTRA_HOSTS=media`, so that `songs` also accepts the `media` container.

Start Locust and open `http://localhost:8089`:

```bash
docker compose -f tests/load/docker-compose.yml up
```

Headless run with a report in `tests/load/reports`:

```bash
LOCUST_HEADLESS=true LOCUST_USERS=50 LOCUST_SPAWN_RATE=5 LOCUST_RUN_TIME=2m docker compose -f tests/load/docker-compose.yml up --abort-on-container-exit
```

### Rootless Podman

In rootless Podman, `user: UID:GID` maps to a sub-UID, so Locust cannot write to `reports`. Add the Podman override. It runs Locust as container root, which is your host user in a rootless setup:

```bash
podman compose -f tests/load/docker-compose.yml -f tests/load/docker-compose.podman.yml up
```

Do not use the override with Docker or rootful Podman.

The local services run `fastapi dev` (one process). The numbers show relative cost, not production speed.

## Run on another server

A run creates users and rooms on the target. Songs download from `SONG_URLS`, so give real urls that you approve. These must be YouTube urls. For another host, set `SONG_EXTRA_HOSTS` of the `songs` service on the target (comma list of host names, no port), and remove it after the run. The run stops if the host is not local and `CONFIRM_PROD` is not `yes`.

```bash
TARGET_HOST=https://example.com CONFIRM_PROD=yes SONG_URLS="https://youtu.be/<id 1>,https://youtu.be/<id 2>" docker compose -f tests/load/docker-compose.yml up
```

## Spike test

`LOAD_SHAPE=spike` replaces the web UI user count: a calm start, a sudden jump to `SPIKE_PEAK_USERS`, then a return to `SPIKE_BASE_USERS`. This is the start of an event, when all guests scan the QR code.

```bash
LOAD_SHAPE=spike SPIKE_PEAK_USERS=300 docker compose -f tests/load/docker-compose.yml up
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TARGET_HOST` | `http://host.docker.internal:8080` | gateway to test |
| `HOST_HEADER` | `localhost` for a local target | `Host` header (`Caddyfile.dev` answers only for `localhost`) |
| `CONFIRM_PROD` | empty | must be `yes` for a non-local target |
| `SONG_URLS` | `http://media/tone-{1,2,3}.mp3` | comma list of song urls. `songs` must accept the hosts, see `SONG_EXTRA_HOSTS` above |
| `POOL_ROOMS` | `5` | shared rooms |
| `POOL_QUEUE_SIZE` | `3` | accepted songs per room. The maximum is the number of `SONG_URLS` |
| `HOT_ROOM_SHARE` | `0.5` | share of guests in the first room |
| `SSE_HOLD_SECONDS` | `60` | time that a viewer holds one stream |
| `LOCUST_USERS`, `LOCUST_SPAWN_RATE`, `LOCUST_RUN_TIME`, `LOCUST_HEADLESS` | `20`, `2`, `1m`, `false` | Locust options |

Use one Locust process. The shared rooms are not shared between workers.
