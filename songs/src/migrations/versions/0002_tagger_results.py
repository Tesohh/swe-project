"""tagger results

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 12:00:00
"""

import sqlalchemy as sa
import sqlmodel
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "tagger_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("p_music", sa.Float(), nullable=False),
        sa.Column("quality", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("genres", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("moods", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("energy", sa.Float(), nullable=False),
        sa.Column("windows", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.add_column("songs", sa.Column("tagger_result_id", sa.Integer(), nullable=True))
    op.create_foreign_key("songs_tagger_result_id_fkey", "songs", "tagger_results", ["tagger_result_id"], ["id"])
    op.drop_column("songs", "genre")
    op.drop_column("songs", "mood")
    op.drop_column("songs", "quality")


def downgrade() -> None:
    op.add_column("songs", sa.Column("quality", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column("songs", sa.Column("mood", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column("songs", sa.Column("genre", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.drop_constraint("songs_tagger_result_id_fkey", "songs", type_="foreignkey")
    op.drop_column("songs", "tagger_result_id")
    op.drop_table("tagger_results")
