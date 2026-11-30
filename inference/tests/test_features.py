import os
import subprocess
from pathlib import Path

import librosa
import numpy as np
import pytest

import src.features
from src.features import EDGE_FRACTION, SAMPLE_RATE, WINDOW_SAMPLES, audio_to_windows, load_audio, window_starts
from src.inference import score_windows
from tests.conftest import DIM, GENRES, MOODS, wav_bytes


def test_window_starts_short_audio_is_one_window():
    assert window_starts(WINDOW_SAMPLES // 2, 6) == [0]


def test_window_starts_one_window_is_centered():
    assert window_starts(WINDOW_SAMPLES + 100, 1) == [50]


def test_window_starts_skip_edges_and_stay_in_bounds():
    n = WINDOW_SAMPLES * 10
    starts = window_starts(n, 6)
    spare = n - WINDOW_SAMPLES
    assert len(starts) == 6
    assert starts == sorted(starts)
    assert starts[0] == int(spare * 0.15)
    assert starts[-1] == int(spare * 0.85)
    assert all(0 <= s and s + WINDOW_SAMPLES <= n for s in starts)


def test_load_audio_resamples_to_mono_16k():
    audio = load_audio(wav_bytes(seconds=1.0, rate=22050))
    assert audio.dtype == np.float32
    assert audio.ndim == 1
    assert abs(len(audio) - SAMPLE_RATE) <= 1


def test_load_audio_caps_length():
    audio = load_audio(wav_bytes(seconds=2.0), max_seconds=1.0)
    assert len(audio) <= SAMPLE_RATE + 1


def test_score_windows(model):
    windows = np.random.default_rng(1).standard_normal((3, 1024, 128)).astype(np.float16)
    scores = score_windows(model, windows)
    assert scores["windows"] == 3
    assert set(scores["genre"]) == set(GENRES)
    assert set(scores["mood"]) == set(MOODS)
    assert 0 <= scores["p_music"] <= 1
    assert scores["embedding"].shape == (DIM,)
    assert np.isclose(np.linalg.norm(scores["embedding"]), 1.0, atol=1e-3)


@pytest.mark.skipif(not os.environ.get("RUN_HF_TESTS"), reason="downloads the AST feature extractor; set RUN_HF_TESTS=1")
def test_audio_to_windows_shape():
    windows = audio_to_windows(load_audio(wav_bytes(seconds=3.0)), 4)
    assert windows.dtype == np.float16
    assert windows.shape == (1, 1024, 128)  # shorter than one window, so one window


@pytest.fixture
def ffmpeg_calls(monkeypatch):
    """librosa fails, so load_audio falls back to a fake ffmpeg that returns 3 samples"""
    calls = []

    def fail(*args, **kwargs):
        raise RuntimeError("cannot decode")

    def run(command, input=None, capture_output=False, check=False):
        calls.append((command, input))
        return subprocess.CompletedProcess(command, 0, stdout=np.array([0.1, 0.2, 0.3], dtype=np.float32).tobytes())

    monkeypatch.setattr(librosa, "load", fail)
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_load_audio_ffmpeg_fallback_bytes(ffmpeg_calls):
    audio = load_audio(b"webm data", max_seconds=5)
    assert audio.dtype == np.float32
    assert np.allclose(audio, [0.1, 0.2, 0.3])
    [(command, given)] = ffmpeg_calls
    assert given == b"webm data"
    assert command[command.index("-i") + 1] == "pipe:0"
    assert command[command.index("-t") + 1] == "5"
    assert command[command.index("-ar") + 1] == str(SAMPLE_RATE)
    assert command[command.index("-ac") + 1] == "1"


def test_load_audio_ffmpeg_fallback_path(ffmpeg_calls):
    path = Path("/songs/a.opus")
    assert np.allclose(load_audio(path), [0.1, 0.2, 0.3])
    [(command, given)] = ffmpeg_calls
    assert given is None
    assert command[command.index("-i") + 1] == str(path)


def test_window_starts_exact_window_is_zero():
    assert window_starts(WINDOW_SAMPLES, 6) == [0]


def test_window_starts_empty_audio_is_zero():
    assert window_starts(0, 6) == [0]


def test_window_starts_zero_windows_is_one_centered_window():
    assert window_starts(WINDOW_SAMPLES + 100, 0) == [50]


def test_window_starts_two_windows_are_the_edges():
    n = WINDOW_SAMPLES * 3
    spare = n - WINDOW_SAMPLES
    assert window_starts(n, 2) == [int(spare * EDGE_FRACTION), int(spare * (1 - EDGE_FRACTION))]


def test_audio_to_windows_with_fake_extractor(monkeypatch):
    calls = []

    def fake_extractor(chunks, sampling_rate, return_tensors):
        calls.append((chunks, sampling_rate, return_tensors))
        return {"input_values": np.ones((len(chunks), 1024, 128), dtype=np.float32)}

    monkeypatch.setattr(src.features, "extractor", lambda: fake_extractor)
    audio = np.arange(WINDOW_SAMPLES * 4, dtype=np.float32)
    windows = audio_to_windows(audio, 3)
    assert windows.dtype == np.float16
    assert windows.shape == (3, 1024, 128)
    [(chunks, rate, tensors)] = calls
    assert (rate, tensors) == (SAMPLE_RATE, "np")
    starts = window_starts(len(audio), 3)
    assert [int(c[0]) for c in chunks] == starts
    assert all(len(c) == WINDOW_SAMPLES for c in chunks)


def test_audio_to_windows_short_audio_gives_one_short_chunk(monkeypatch):
    calls = []

    def fake_extractor(chunks, sampling_rate, return_tensors):
        calls.append(chunks)
        return {"input_values": np.zeros((len(chunks), 1024, 128), dtype=np.float32)}

    monkeypatch.setattr(src.features, "extractor", lambda: fake_extractor)
    windows = audio_to_windows(np.zeros(100, dtype=np.float32), 6)
    assert windows.shape == (1, 1024, 128)
    assert [len(c) for c in calls[0]] == [100]
