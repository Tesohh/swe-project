import json

import numpy as np
import pytest
import torch
from safetensors.torch import save_file

import src.inference
import src.model_dep
from src.inference import DEFAULT_REPO, DEFAULT_REVISION, load_from_hub, load_model, main, predict_file, score_windows
from src.main import AnalyzeResult, get_top_k
from tests.conftest import DIM, GENRES, MOODS, FakeModel


def random_windows(n: int, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal((n, 1024, 128)).astype(np.float16)


@pytest.fixture
def fake_trunk(monkeypatch):
    """load_model builds a FakeModel, because MultiTaskAST reads the AST config from Hugging Face"""
    built = []

    def build(n_genre, n_mood, pretrained):
        built.append((n_genre, n_mood, pretrained))
        return FakeModel()

    monkeypatch.setattr(src.inference, "MultiTaskAST", build)
    return built


def test_get_top_k_zero_is_empty():
    assert get_top_k({"a": 0.1, "b": 0.9}, 0) == {}


def test_get_top_k_empty_dict():
    assert get_top_k({}, 3) == {}


def test_get_top_k_negative_drops_from_end():
    # record behavior: a negative k is a python slice, so it drops the lowest scores
    assert get_top_k({"a": 0.1, "b": 0.9, "c": 0.5}, -1) == {"b": 0.9, "c": 0.5}


def test_get_top_k_ties_keep_input_order():
    assert list(get_top_k({"a": 0.5, "b": 0.5, "c": 0.5}, 2)) == ["a", "b"]


def test_get_top_k_float_is_truncated():
    assert get_top_k({"a": 0.1, "b": 0.9, "c": 0.5}, 2.9) == {"b": 0.9, "c": 0.5}


def test_analyze_result_from_scores():
    scores = {
        "embedding": np.array([0.6, 0.8], dtype=np.float32),
        "p_music": 0.9,
        "genre": {"rock": 0.1, "pop": 0.7, "jazz": 0.4, "metal": 0.2},
        "mood": {"happy": 0.3, "sad": 0.8},
        "energy": 0.5,
        "windows": 6,
    }
    result = AnalyzeResult.from_scores(scores)
    assert result.genre == {"pop": 0.7, "jazz": 0.4, "metal": 0.2}
    assert result.mood == {"sad": 0.8, "happy": 0.3}
    assert result.p_music == 0.9
    assert result.energy == 0.5
    assert result.windows == 6
    assert result.embedding == pytest.approx([0.6, 0.8])
    assert isinstance(result.embedding, list)
    assert AnalyzeResult.from_scores(scores, top_k=1).genre == {"pop": 0.7}


def test_get_model_reads_env_and_caches(monkeypatch):
    calls = []
    monkeypatch.setattr(src.model_dep, "load_from_hub", lambda repo, revision: calls.append((repo, revision)) or object())
    monkeypatch.setenv("MODEL_REPO", "someone/model")
    monkeypatch.setenv("MODEL_REVISION", "abc123")
    src.model_dep.get_model.cache_clear()
    try:
        first = src.model_dep.get_model()
        assert src.model_dep.get_model() is first
        assert calls == [("someone/model", "abc123")]
    finally:
        src.model_dep.get_model.cache_clear()


def test_get_model_defaults(monkeypatch):
    calls = []
    monkeypatch.setattr(src.model_dep, "load_from_hub", lambda repo, revision: calls.append((repo, revision)) or object())
    monkeypatch.delenv("MODEL_REPO", raising=False)
    monkeypatch.delenv("MODEL_REVISION", raising=False)
    src.model_dep.get_model.cache_clear()
    try:
        src.model_dep.get_model()
        assert calls == [(DEFAULT_REPO, DEFAULT_REVISION)]
    finally:
        src.model_dep.get_model.cache_clear()


def test_load_model_safetensors(tmp_path, fake_trunk):
    source = FakeModel()
    path = tmp_path / "model.safetensors"
    save_file(source.state_dict(), path)
    (tmp_path / "config.json").write_text(json.dumps({"genres": GENRES, "moods": MOODS}))

    model = load_model(path, device="cpu")
    assert fake_trunk == [(len(GENRES), len(MOODS), False)]
    assert model.genres == GENRES
    assert model.moods == MOODS
    assert not model.training
    for name, tensor in source.state_dict().items():
        assert torch.equal(model.state_dict()[name], tensor)


def test_load_model_pt(tmp_path, fake_trunk):
    source = FakeModel()
    path = tmp_path / "model.pt"
    torch.save({"genres": ("a", "b"), "moods": ("c",), "model": source.state_dict()}, path)

    model = load_model(str(path), device="cpu")
    assert fake_trunk == [(2, 1, False)]
    assert model.genres == ["a", "b"]
    assert model.moods == ["c"]
    assert not model.training
    for name, tensor in source.state_dict().items():
        assert torch.equal(model.state_dict()[name], tensor)


def test_load_from_hub_pins_revision(monkeypatch, tmp_path):
    import huggingface_hub

    downloads, loads = [], []
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda repo, revision: downloads.append((repo, revision)) or str(tmp_path))
    monkeypatch.setattr(src.inference, "load_model", lambda path, device: loads.append((path, device)) or "model")

    assert load_from_hub() == "model"
    assert downloads == [(DEFAULT_REPO, DEFAULT_REVISION)]
    assert loads == [(tmp_path / "model.safetensors", None)]


def test_predict_file(monkeypatch, model, tmp_path):
    monkeypatch.setattr(src.inference, "load_windows", lambda path: random_windows(4))
    result = predict_file(model, tmp_path / "a.mp3", top_k=2, mood_threshold=0.0)
    assert set(result) == {"p_music", "genre", "mood", "energy", "windows"}
    assert result["windows"] == 4
    assert len(result["genre"]) == 2
    assert [p for _, p in result["genre"]] == sorted((p for _, p in result["genre"]), reverse=True)
    # threshold 0 keeps every mood
    assert {name for name, _ in result["mood"]} == set(MOODS)
    assert [p for _, p in result["mood"]] == sorted((p for _, p in result["mood"]), reverse=True)
    assert result["p_music"] == round(result["p_music"], 3)


def test_predict_file_mood_threshold(monkeypatch, model, tmp_path):
    monkeypatch.setattr(src.inference, "load_windows", lambda path: random_windows(4))
    assert predict_file(model, tmp_path / "a.mp3", mood_threshold=1.1)["mood"] == []


def test_main_with_checkpoint_and_npy(monkeypatch, model, tmp_path, capsys):
    loads = []
    monkeypatch.setattr(src.inference, "load_model", lambda path: loads.append(path) or model)
    monkeypatch.setattr(src.inference, "load_from_hub", lambda: pytest.fail("must not download"))
    files = []
    for i, name in enumerate(["one", "two"]):
        path = tmp_path / f"{name}.npy"
        np.save(path, random_windows(2, seed=i))
        files.append(str(path))
    out = tmp_path / "vectors.npz"

    assert main([*files, "--checkpoint", str(tmp_path / "m.pt"), "--top-k", "2", "--save-embeddings", str(out)]) == 0
    assert loads == [tmp_path / "m.pt"]
    printed = capsys.readouterr().out
    assert "== one.npy (2 window(s))" in printed
    assert "== two.npy (2 window(s))" in printed
    assert "saved 2 embeddings" in printed
    saved = np.load(out)
    assert list(saved["names"]) == ["one", "two"]
    assert saved["vectors"].shape == (2, DIM)


def test_main_without_checkpoint_uses_hub(monkeypatch, model, tmp_path):
    monkeypatch.setattr(src.inference, "load_from_hub", lambda: model)
    monkeypatch.setattr(src.inference, "load_windows", lambda path: random_windows(1))
    assert main([str(tmp_path / "a.mp3")]) == 0


def test_score_windows_duplicates_equal_one_window(model):
    one = random_windows(1)
    single = score_windows(model, one)
    repeated = score_windows(model, np.repeat(one, 3, axis=0))
    assert repeated["windows"] == 3
    assert repeated["p_music"] == pytest.approx(single["p_music"], abs=1e-3)
    assert repeated["energy"] == pytest.approx(single["energy"], abs=1e-3)
    assert np.allclose(repeated["embedding"], single["embedding"], atol=1e-3)
    for name in GENRES:
        assert repeated["genre"][name] == pytest.approx(single["genre"][name], abs=1e-3)
    for name in MOODS:
        assert repeated["mood"][name] == pytest.approx(single["mood"][name], abs=1e-3)


def test_score_windows_averages_windows(model):
    windows = random_windows(2)
    both = score_windows(model, windows)
    first = score_windows(model, windows[:1])
    second = score_windows(model, windows[1:])
    for name in GENRES:
        assert both["genre"][name] == pytest.approx((first["genre"][name] + second["genre"][name]) / 2, abs=1e-3)
    assert both["p_music"] == pytest.approx((first["p_music"] + second["p_music"]) / 2, abs=1e-3)
