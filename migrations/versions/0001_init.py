"""init schema

Revision ID: 0001
Revises:
Create Date: 2026-06-12
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("tg_user_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("username", sa.String),
        sa.Column("plan", sa.String, nullable=False, server_default="free"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now()),
    )
    op.create_index("ix_users_tg_user_id", "users", ["tg_user_id"])

    op.create_table(
        "connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", sa.BigInteger,
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("broker", sa.String, nullable=False, server_default="alfa"),
        sa.Column("connector", sa.String, nullable=False, server_default="alfa_stub"),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("live_view_url", sa.String),
        sa.Column("error", sa.String),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now()),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_connections_user_id", "connections", ["user_id"])
    op.create_index("ix_connections_status", "connections", ["status"])

    op.create_table(
        "encrypted_sessions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("connection_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("connections.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("algo", sa.String, nullable=False, server_default="AES-256-GCM"),
        sa.Column("nonce", sa.LargeBinary, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now()),
    )

    op.create_table(
        "portfolio_snapshots",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("connection_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("connections.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("total_value", sa.Numeric(20, 2), nullable=False),
        sa.Column("currency", sa.String, nullable=False, server_default="RUB"),
        sa.Column("profit_loss", sa.Numeric(20, 2), server_default="0"),
        sa.Column("positions", postgresql.JSONB, server_default="[]"),
        sa.Column("captured_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now()),
    )
    op.create_index("ix_snap_conn_time", "portfolio_snapshots",
                    ["connection_id", "captured_at"])

    op.create_table(
        "alerts",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger,
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("type", sa.String, nullable=False),
        sa.Column("payload", postgresql.JSONB, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now()),
    )
    op.create_index("ix_alerts_user_id", "alerts", ["user_id"])


def downgrade() -> None:
    op.drop_table("alerts")
    op.drop_table("portfolio_snapshots")
    op.drop_table("encrypted_sessions")
    op.drop_table("connections")
    op.drop_table("users")
