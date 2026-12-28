import pytest

import src.download
from src.download import _remove_files, _song_lock, ensure_file, song_file
from src.models import Song


@pytest.fixture
def songs_dir():
    src.download.SONGS_DIR.mkdir(parents=True)
    return src.download.SONGS_DIR


def test_song_file_none_id():
    assert song_file(None) is None


def test_song_file_missing(songs_dir):
    assert song_file(1) is None


def test_song_file_found(songs_dir):
    (songs_dir / "1.m4a").write_bytes(b"x")
    assert song_file(1) == songs_dir / "1.m4a"


@pytest.mark.parametrize("name", ["1.mp3.part", "1.webm.ytdl", "1.partial", "1.frag"])
def test_song_file_ignores_partials(songs_dir, name):
    (songs_dir / name).write_bytes(b"x")
    assert song_file(1) is None


def test_song_file_does_not_match_other_ids(songs_dir):
    (songs_dir / "11.mp3").write_bytes(b"x")
    assert song_file(1) is None


def test_song_file_prefers_complete_over_partial(songs_dir):
    # "1.m4a.part" sorts before "1.mp3", so the partial must be skipped
    (songs_dir / "1.m4a.part").write_bytes(b"x")
    (songs_dir / "1.mp3").write_bytes(b"x")
    assert song_file(1) == songs_dir / "1.mp3"


def test_remove_files_keeps_other_ids(songs_dir):
    for name in ["1.mp3", "1.mp3.part", "1.webm.part-Frag3", "2.mp3", "2.mp3.part", "11.frag"]:
        (songs_dir / name).write_bytes(b"x")
    _remove_files(1)
    assert sorted(path.name for path in songs_dir.iterdir()) == ["11.frag", "2.mp3", "2.mp3.part"]


def test_song_lock_is_per_id():
    assert _song_lock(1) is _song_lock(1)
    assert _song_lock(1) is not _song_lock(2)


def test_ensure_file_skips_the_download_when_the_file_exists(songs_dir, session, ydl):
    song = Song(title="t", artist=None, found_by="x", source_url="https://youtu.be/x")
    session.add(song)
    session.commit()
    (songs_dir / f"{song.id}.mp3").write_bytes(b"x")
    assert ensure_file(session, song) == songs_dir / f"{song.id}.mp3"
    assert ydl.download_calls == []
