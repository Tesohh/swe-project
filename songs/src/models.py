from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

EMBEDDING_DIM = 768  # size of the tagger embedding (pooled AST trunk vector)


class TaggerResult(SQLModel, table=True):
    """What the tagger (inference) service reports for the audio of a song."""

    __tablename__ = "tagger_results"

    id: int | None = Field(default=None, primary_key=True)

    p_music: float  # 0..1, probability that the audio is music
    quality: str  # "good" or "not_music" (anything that isn't "good" is rejected)
    genres: dict[str, float] = Field(sa_column=Column(JSONB, nullable=False))  # top genres -> certainty. JSONB does not keep key order
    moods: dict[str, float] = Field(sa_column=Column(JSONB, nullable=False))  # top moods -> certainty. JSONB does not keep key order
    energy: float
    windows: int  # audio windows the tagger scored
    embedding: list[float] = Field(sa_column=Column(Vector(EMBEDDING_DIM), nullable=False))  # unit length


class Song(SQLModel, table=True):
    __tablename__ = "songs"
    # one row per song, for all url forms of it
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_song_source"),)

    id: int | None = Field(default=None, primary_key=True)

    title: str
    artist: str | None

    found_by: str = Field(nullable=False)  # how was this song found? eg. "despacito" or "https://www.youtube.com/watch?v=6UU5Fzz661k"

    source_url: str | None = Field(default=None, index=True, unique=True)  # url yt-dlp downloaded the song from, in the standard form
    source: str | None = None  # "youtube", or "url" for another host
    source_id: str | None = None  # video id (eg. "6UU5Fzz661k"). For the source "url", the url
    uploader: str | None = None  # channel/artist name reported by yt-dlp
    duration: int | None = None  # seconds of the audio

    # null until the tagger scored the song
    tagger_result_id: int | None = Field(default=None, foreign_key="tagger_results.id")
    tagger_result: TaggerResult | None = Relationship()
