"""song source

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28 20:00:00
"""

import re
from collections import defaultdict
from urllib.parse import urlsplit

import sqlalchemy as sa
import sqlmodel
from alembic import op
from alembic.util import CommandError

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
HELP = 'Nothing was changed. See "Reset an old database" in README.md, or correct these rows by hand'


def upgrade() -> None:
    op.add_column("songs", sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    # an update can give a row the url that another row still has
    op.drop_index(op.f("ix_songs_source_url"), table_name="songs")
    _fill_source()
    op.create_index(op.f("ix_songs_source_url"), "songs", ["source_url"], unique=True)
    op.create_unique_constraint("uq_song_source", "songs", ["source", "source_id"])


def _fill_source() -> None:
    """Sets the source of the old rows. Stops if two rows are the same song, because the queues keep their ids."""
    conn = op.get_bind()
    songs: dict[tuple[str, str], list[int]] = defaultdict(list)
    no_video_id = []
    for row in conn.execute(sa.text("SELECT id, source_url, source_id FROM songs WHERE source_url IS NOT NULL ORDER BY id")).all():
        source, source_id, url = "url", row.source_url, row.source_url
        if urlsplit(row.source_url).hostname in YOUTUBE_HOSTS:
            if not re.fullmatch(r"[0-9A-Za-z_-]{11}", row.source_id or ""):
                no_video_id.append(row.id)
                continue
            source, source_id, url = "youtube", row.source_id, f"https://www.youtube.com/watch?v={row.source_id}"
        songs[source, source_id].append(row.id)
        conn.execute(
            sa.text("UPDATE songs SET source = :source, source_id = :source_id, source_url = :url WHERE id = :id"),
            {"source": source, "source_id": source_id, "url": url, "id": row.id},
        )

    if no_video_id:
        raise CommandError(f"Songs with a YouTube url but no video id: {no_video_id}. {HELP}")
    duplicates = [ids for ids in songs.values() if len(ids) > 1]
    if duplicates:
        raise CommandError(f"Song ids with the same video: {duplicates}. {HELP}")


def downgrade() -> None:
    op.drop_constraint("uq_song_source", "songs", type_="unique")
    op.drop_column("songs", "source")
