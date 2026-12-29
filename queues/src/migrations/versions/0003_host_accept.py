"""host accept

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-29 18:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # old rows get false: it is not known if an old rejected entry has an audio file, so the host cannot accept it
    for column in ("by_host", "gate_rejected"):
        op.add_column("queue_items", sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false()))
        op.alter_column("queue_items", column, server_default=None)
    op.create_check_constraint("ck_queue_gate_rejected", "queue_items", "NOT gate_rejected OR state = 'rejected'")


def downgrade() -> None:
    op.drop_constraint("ck_queue_gate_rejected", "queue_items", type_="check")
    op.drop_column("queue_items", "gate_rejected")
    op.drop_column("queue_items", "by_host")
