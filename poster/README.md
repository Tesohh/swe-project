# Project poster (A1)

Question: can one audio model tag songs for a live queue?

Build:
- `uv run --with typst --with matplotlib --with qrcode --with numpy python make_assets.py` (spectrogram and QR codes)
- `uv run --with typst python build.py` (writes `poster.pdf`)
- `python wordcount.py` (limit is 200 words, names and sources are not in `text.json`)

Similarity panel (needs the test audio, so run it on a machine that can reach YouTube):
- `cd ml && uv run --extra cpu --group train python ../poster/make_similarity.py --fetch`
- It embeds the 87 test songs with the published model and writes `poster/data/embeddings.npz` and `poster/data/similarity.json`
- Then `python build.py` adds the panel. Without `similarity.json` the poster has no panel
- `python build.py --demo` uses random vectors for a layout test only, never use that PDF

Layout follows the hand sketch: header, pipeline on the left, description and weights QR on top, 2D vector view on the right, lower half free.
- `python build.py --results` adds the result charts, the nearest-song panel and the conclusion in the lower half
- `python wordcount.py --results` counts the words with them
- Without `data/vectors2d.json` the 2D view is a schematic. `make_similarity.py` writes the real one (song A = first reggae song, B = nearest to A, C = least similar to A)

Notes:
- The text is in `text.json`, the layout in `poster.typ`. Font is Inter
- The spectrogram is synthetic, pass `--audio <file>` to `make_assets.py` for a real song
- Team names are placeholders in `poster.typ`

Numbers (all from `ml/hf/MODEL_CARD.md`):
- Genre top-1 / top-3, easy set: 76% / 91%. Hard set: 69% / 89%
- Music score per clip group: the "Music-or-not head" table
- Music or not 98.9%, mood mAP 0.506, 17,400 tracks, 55 minutes, 86.2 M parameters
