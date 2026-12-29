"""add global chat experience (stats per user, days of users and servers, experience of a message)

Revision ID: f2b7c9d4a816
Revises: c8a2e5f4d190
Create Date: 2026-12-29 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2b7c9d4a816"
down_revision: str | None = "c8a2e5f4d190"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("global_chat_message", sa.Column("xp", sa.SmallInteger(), server_default="0", nullable=False))
    op.create_table(
        "global_chat_user_stats",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("xp", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("messages", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("last_xp_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "global_chat_user_day",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("xp", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("user_id", "day"),
    )
    op.create_index("ix_global_chat_user_day_day", "global_chat_user_day", ["day"])
    op.create_table(
        "global_chat_guild_day",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("messages", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("guild_id", "day"),
    )
    op.create_index("ix_global_chat_guild_day_day", "global_chat_guild_day", ["day"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("global_chat_guild_day")
    op.drop_table("global_chat_user_day")
    op.drop_table("global_chat_user_stats")
    op.drop_column("global_chat_message", "xp")
