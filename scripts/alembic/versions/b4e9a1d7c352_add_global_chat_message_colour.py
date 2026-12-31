"""add global chat message colour (the colour a Veteran chose for the bar of their messages)

Revision ID: b4e9a1d7c352
Revises: a6d3f8c1e924
Create Date: 2026-12-30 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e9a1d7c352"
down_revision: str | None = "a6d3f8c1e924"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("global_chat_user", sa.Column("message_colour", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("global_chat_user", "message_colour")
