"""Build the data for the similarity panel of the poster.

Embeds the held-out test songs (ml/data/test_songs.jsonl) with the published model,
then writes poster/data/embeddings.npz and poster/data/similarity.json.
Audio is read from the ml cache (ml/data/test_audio) and never copied here.

Run from the ml directory so that the `ml` package is importable:
    cd ml && uv run --extra cpu --group train python ../poster/make_similarity.py --fetch
Recompute the json from saved vectors only:   ... --from-embeddings
Layout test with random vectors (not real):   ... --demo
"""

import argparse
import json
from pathlib import Path

import numpy as np

DATA = Path(__file__).parent / "data"
EMBEDDINGS = DATA / "embeddings.npz"
HF_REPO = "tesohh/music-tagger-ast"
HF_REVISION = "861bdcf71b6eb9fc1fb232bbf40c7c2d0539435a"
QUERY_GENRES = ("reggae", "metal")  # rule: the first song of these genres in the list file
TOP_K = 4


def embed_songs(songs: list[dict], checkpoint: Path | None, fetch: bool) -> tuple[list[dict], np.ndarray]:
    from huggingface_hub import snapshot_download

    from ml.evaluate import TEST_AUDIO, cached_windows, fetch_missing
    from ml.inference import load_model, score_windows

    if fetch:
        fetch_missing(songs)
    path = checkpoint or Path(snapshot_download(HF_REPO, revision=HF_REVISION)) / "model.safetensors"
    model = load_model(path)
    kept, vectors = [], []
    for song in songs:
        files = list(TEST_AUDIO.glob(f"{song['file']}.*"))
        if not files:
            print(f"no audio, skipped: {song['query']}")
            continue
        vectors.append(score_windows(model, cached_windows(song, files[0]))["embedding"])
        kept.append(song)
        print(f"embedded {len(kept)}: {song['query']}", flush=True)
    return kept, np.stack(vectors)


def demo_songs(songs: list[dict]) -> tuple[list[dict], np.ndarray]:
    """Random vectors with one cluster per genre. Only for a layout test, never for the poster."""
    rng = np.random.default_rng(0)
    centers = {g: rng.normal(size=768) for g in sorted({s["expect"] for s in songs})}
    vectors = np.stack([centers[s["expect"]] + rng.normal(scale=1.6, size=768) for s in songs])
    return songs, vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def artist(song: dict) -> str:
    return song["query"].split(" - ")[0]


def summarize(songs: list[dict], vectors: np.ndarray) -> dict:
    genres = np.array([s["expect"] for s in songs])
    sim = vectors @ vectors.T  # unit vectors: dot product is cosine similarity
    order = sorted(range(len(songs)), key=lambda i: (genres[i], songs[i]["query"]))
    ranked = [[j for j in np.argsort(-sim[i]) if j != i] for i in range(len(songs))]  # leave-one-out
    top1 = float(np.mean([genres[r[0]] == genres[i] for i, r in enumerate(ranked)]))
    top3 = float(np.mean([any(genres[j] == genres[i] for j in r[:3]) for i, r in enumerate(ranked)]))
    within = float(np.mean([sim[i, j] for i in range(len(songs)) for j in range(len(songs)) if i != j and genres[i] == genres[j]]))
    across = float(np.mean([sim[i, j] for i in range(len(songs)) for j in range(len(songs)) if genres[i] != genres[j]]))
    queries = []
    for genre in QUERY_GENRES:
        i = next((k for k, g in enumerate(genres) if g == genre), None)
        if i is None:
            continue
        queries.append({
            "artist": artist(songs[i]), "query": songs[i]["query"], "genre": genre,
            "neighbors": [
                {"artist": artist(songs[j]), "query": songs[j]["query"], "genre": str(genres[j]), "score": round(float(sim[i, j]), 3)}
                for j in ranked[i][:TOP_K]
            ],
        })
    return {
        "n": len(songs),
        "nn_same_genre_top1": round(top1, 3),
        "nn_same_genre_top3": round(top3, 3),
        "mean_sim_same_genre": round(within, 3),
        "mean_sim_other_genre": round(across, 3),
        "order": [{"artist": artist(songs[i]), "genre": str(genres[i])} for i in order],
        "matrix": [[round(float(sim[i, j]), 3) for j in order] for i in order],
        "queries": queries,
    }


def vectors_2d(songs: list[dict], vectors: np.ndarray) -> dict:
    """Three songs as unit arrows in a 2D PCA view, with their true cosine to song A.

    A: first song of QUERY_GENRES[0]. B: nearest to A. C: least similar to A.
    The vectors are centered (mean song = origin), then projected on the first two components.
    """
    genres = [s["expect"] for s in songs]
    a = genres.index(QUERY_GENRES[0])
    sim = vectors @ vectors[a]
    sim[a] = np.nan
    b, c = int(np.nanargmax(sim)), int(np.nanargmin(sim))
    centered = vectors - vectors.mean(axis=0)
    _, _, components = np.linalg.svd(centered, full_matrices=False)
    coords = centered @ components[:2].T

    def entry(i: int, with_cos: bool) -> dict:
        x, y = coords[i] / np.linalg.norm(coords[i])
        out = {"artist": artist(songs[i]), "query": songs[i]["query"], "genre": genres[i], "x": round(float(x), 4), "y": round(float(y), 4)}
        if with_cos:
            out["cos"] = round(float(vectors[i] @ vectors[a]), 3)
        return out

    return {"a": entry(a, False), "b": entry(b, True), "c": entry(c, True)}


def main() -> None:
    from ml.evaluate import load_songs

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--checkpoint", type=Path, default=None, help="local .safetensors or .pt, default: Hugging Face")
    parser.add_argument("--fetch", action="store_true", help="download missing test audio with yt-dlp")
    parser.add_argument("--from-embeddings", action="store_true", help="skip the model, read saved vectors")
    parser.add_argument("--demo", action="store_true", help="random vectors, writes demo_*.json only")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    songs = load_songs()
    if args.demo:
        kept, vectors = demo_songs(songs)
        out = DATA / "demo_similarity.json"
        vec_out = DATA / "demo_vectors2d.json"
    elif args.from_embeddings:
        saved = np.load(EMBEDDINGS, allow_pickle=False)
        by_file = {s["file"]: s for s in songs}
        kept, vectors = [by_file[f] for f in saved["files"]], saved["vectors"]
        out = DATA / "similarity.json"
        vec_out = DATA / "vectors2d.json"
    else:
        kept, vectors = embed_songs(songs, args.checkpoint, args.fetch)
        np.savez_compressed(EMBEDDINGS, files=[s["file"] for s in kept], vectors=vectors.astype(np.float16))
        vectors = vectors.astype(np.float16).astype(np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        out = DATA / "similarity.json"
        vec_out = DATA / "vectors2d.json"
    result = summarize(kept, vectors)
    out.write_text(json.dumps(result, separators=(",", ":")))
    vec_out.write_text(json.dumps(vectors_2d(kept, vectors), separators=(",", ":")))
    print(f"wrote {out}: {result['n']} songs, nearest song same genre {result['nn_same_genre_top1']:.0%} (top-3 {result['nn_same_genre_top3']:.0%})")
    print(f"mean similarity: same genre {result['mean_sim_same_genre']}, other genre {result['mean_sim_other_genre']}")
    for q in result["queries"]:
        print(f"== {q['query']} ({q['genre']})")
        for n in q["neighbors"]:
            print(f"   {n['score']:.3f}  {n['query']} ({n['genre']})")


if __name__ == "__main__":
    main()
