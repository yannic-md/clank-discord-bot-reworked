"""add global chat card colour (the colour a user chose for their level card)

Revision ID: a6d3f8c1e924
Revises: f2b7c9d4a816
Create Date: 2026-12-29 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6d3f8c1e924"
down_revision: str | None = "f2b7c9d4a816"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("global_chat_user", sa.Column("card_colour", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("global_chat_user", "card_colour")
