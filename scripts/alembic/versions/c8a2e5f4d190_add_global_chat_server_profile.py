"""add global chat server profile (description, invite visibility, webhook identity)

Revision ID: c8a2e5f4d190
Revises: b4d8e1f6a3c9
Create Date: 2026-12-28 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = "c8a2e5f4d190"
down_revision: str | None = "b4d8e1f6a3c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("global_chat_guild", sa.Column("description", sa.String(length=100), nullable=True))
    op.add_column("global_chat_guild", sa.Column("invite_public", sa.Boolean(), nullable=True))
    op.add_column("global_chat_guild", sa.Column("webhook_name", sa.String(length=80), nullable=True))
    op.add_column("global_chat_guild", sa.Column("webhook_avatar", mysql.MEDIUMBLOB(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("global_chat_guild", "webhook_avatar")
    op.drop_column("global_chat_guild", "webhook_name")
    op.drop_column("global_chat_guild", "invite_public")
    op.drop_column("global_chat_guild", "description")
