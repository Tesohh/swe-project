"""Songs: real download with yt-dlp from the media container, and streaming through the gateway."""

from conftest import anonymous, download, media_url


def test_download_stores_song():
    song = download(1)
    assert song["id"] is not None
    assert song["source_url"] == media_url(1)
    assert song["title"] == "tone-1"
    assert song["filename"].startswith(f"{song['id']}.")
    # inference does not run in e2e, so the song stays untagged
    assert song["tagger_result"] is None
    assert not {"genre", "mood", "quality"} & song.keys()


def test_same_url_reuses_song():
    assert download(2)["id"] == download(2)["id"]


def test_info():
    song = download(1)
    with anonymous() as client:
        response = client.get(f"/api/song/info/{song['id']}")
    assert response.status_code == 200
    assert response.json()["song"] == song


def test_info_missing_is_404():
    with anonymous() as client:
        assert client.get("/api/song/info/999999999").status_code == 404


def test_stream_returns_audio():
    song = download(1)
    with anonymous() as client:
        response = client.get(f"/api/song/stream/{song['id']}")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("audio/")
        assert len(response.content) > 1000

        # range requests, for seeking in the player
        partial = client.get(f"/api/song/stream/{song['id']}", headers={"Range": "bytes=0-99"})
    assert partial.status_code == 206
    assert len(partial.content) == 100


def test_not_a_url_is_422():
    with anonymous() as client:
        assert client.post("/api/song/download", params={"url": "some song name"}).status_code == 422


def test_missing_source_is_400():
    with anonymous() as client:
        assert client.post("/api/song/download", params={"url": "http://media/missing.mp3"}).status_code == 400


def test_stream_missing_song_is_404():
    with anonymous() as client:
        assert client.get("/api/song/stream/999999999").status_code == 404


def test_range_response_headers():
    song = download(1)
    with anonymous() as client:
        size = len(client.get(f"/api/song/stream/{song['id']}").content)
        response = client.get(f"/api/song/stream/{song['id']}", headers={"Range": "bytes=0-99"})
    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes 0-99/{size}"
    assert response.headers["accept-ranges"] == "bytes"


def test_download_without_url_is_422():
    with anonymous() as client:
        assert client.post("/api/song/download").status_code == 422


def test_song_in_queue_entry_equals_info(host, guest):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 2)
    with anonymous() as client:
        info = client.get(f"/api/song/info/{entry['song_id']}").json()["song"]
    assert entry["song"] == info
