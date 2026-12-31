"""add global chat rank name (what a Legend calls their rank)

Revision ID: c2d7e9f4a183
Revises: b4e9a1d7c352
Create Date: 2026-12-31 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d7e9f4a183"
down_revision: str | None = "b4e9a1d7c352"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("global_chat_user", sa.Column("rank_name", sa.String(length=20), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("global_chat_user", "rank_name")
