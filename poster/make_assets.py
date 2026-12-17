"""Build poster assets: illustrative spectrogram PNG and QR code SVGs.

The spectrogram is synthetic (chords plus drum hits). Pass --audio to use a real file
through the project feature code instead (needs the `ml` environment).
"""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import qrcode
import qrcode.image.svg

ASSETS = Path(__file__).parent / "assets"
SR = 16000
SECONDS = 10.24
QR_LINKS = {
    "qr_code.svg": "https://github.com/Tesohh/swe-project",
    "qr_model.svg": "https://huggingface.co/tesohh/music-tagger-ast",
}


def decay(t: np.ndarray, k: float, rate: float) -> np.ndarray:
    return np.exp(-np.clip(t - k, 0, None) * rate) * (t >= k)


def synthetic_song() -> np.ndarray:
    rng = np.random.default_rng(7)
    t = np.arange(int(SR * SECONDS)) / SR
    audio = np.zeros_like(t)
    chords = [(220.0, 277.2, 329.6), (196.0, 246.9, 293.7), (174.6, 220.0, 261.6), (196.0, 246.9, 293.7)]
    for i, chord in enumerate(chords):
        sel = (t >= i * SECONDS / 4) & (t < (i + 1) * SECONDS / 4)
        for f in chord:
            for h in range(1, 7):
                audio += sel * np.sin(2 * np.pi * f * h * t) / h**1.4 * 0.25
    beat = 0.5
    for k in np.arange(0, SECONDS, beat):
        env = decay(t, k, 30)
        audio += env * np.sin(2 * np.pi * 55 * (1 + 2 * np.exp(-(t - k) * 40)) * (t - k)) * 1.5  # kick
        if int(k / beat) % 2 == 1:
            audio += decay(t, k, 25) * rng.normal(0, 0.6, t.size)  # snare
    for k in np.arange(beat / 2, SECONDS, beat):
        audio += decay(t, k, 90) * rng.normal(0, 0.25, t.size)  # hat
    return audio / np.abs(audio).max()


def spectrogram(audio: np.ndarray, n_bins: int = 96) -> np.ndarray:
    win, hop, n_fft = 1024, 160, 4096
    frames = np.lib.stride_tricks.sliding_window_view(audio, win)[::hop] * np.hanning(win)
    mag = np.abs(np.fft.rfft(frames, n=n_fft, axis=1))
    freqs = np.fft.rfftfreq(n_fft, 1 / SR)
    targets = np.geomspace(70, 7500, n_bins)
    out = np.stack([np.interp(targets, freqs, row) for row in mag])
    return np.log10(out**2 + 1e-3).T


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, default=None)
    args = parser.parse_args()
    ASSETS.mkdir(exist_ok=True)
    if args.audio:
        from ml.features import load_audio

        audio = load_audio(args.audio)[: int(SR * SECONDS)]
    else:
        audio = synthetic_song()
    spec = spectrogram(audio)
    fig = plt.figure(figsize=(4, 4), dpi=300)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.imshow(spec, origin="lower", aspect="auto", cmap="magma", vmin=np.percentile(spec, 20), vmax=spec.max())
    ax.axis("off")
    fig.savefig(ASSETS / "spectrogram.png")
    for name, url in QR_LINKS.items():
        qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=0).save(ASSETS / name)


if __name__ == "__main__":
    main()
