"""Actions that many song tests share."""


def request_song(client, url: str):
    """The two calls of the queues service: metadata, then download. Gives the first answer that is not 200."""
    response = client.post("/internal/songs/metadata", json={"query": url})
    return download_id(client, response.json()["song"]["id"]) if response.status_code == 200 else response


def download_id(client, song_id: int):
    return client.post(f"/internal/songs/{song_id}/download")
