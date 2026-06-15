"""notify settings on users

Revision ID: 0002
Revises: 0001
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column(
        "notify_moves", sa.Boolean(), nullable=False, server_default="true"))
    op.add_column("users", sa.Column(
        "notify_threshold", sa.Numeric(6, 2), nullable=False, server_default="5.0"))


def downgrade() -> None:
    op.drop_column("users", "notify_threshold")
    op.drop_column("users", "notify_moves")
