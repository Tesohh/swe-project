"""background download

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-28 22:10:00.000000
"""

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

OLD_STATES = "state IN ('requested', 'queued', 'playing', 'paused', 'played')"
NEW_STATES = "state IN ('downloading', 'requested', 'queued', 'playing', 'paused', 'played', 'rejected')"


def upgrade() -> None:
    op.add_column("queue_items", sa.Column("reject_reason", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.drop_constraint("ck_queue_state", "queue_items", type_="check")
    op.create_check_constraint("ck_queue_state", "queue_items", NEW_STATES)


def downgrade() -> None:
    # the old version has no such states. The host decides about a song that was in download
    op.execute("DELETE FROM queue_items WHERE state = 'rejected'")
    op.execute("UPDATE queue_items SET state = 'requested' WHERE state = 'downloading'")
    op.drop_constraint("ck_queue_state", "queue_items", type_="check")
    op.create_check_constraint("ck_queue_state", "queue_items", OLD_STATES)
    op.drop_column("queue_items", "reject_reason")
