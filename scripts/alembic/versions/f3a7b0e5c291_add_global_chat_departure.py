"""remember when a server left the global chat, to announce it again when it comes back after a long time

Revision ID: f3a7b0e5c291
Revises: e2c6a9d4b178
Create Date: 2026-12-15 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3a7b0e5c291'
down_revision: Union[str, Sequence[str], None] = 'e2c6a9d4b178'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'global_chat_departure',
        sa.Column('guild_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('left_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('guild_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('global_chat_departure')
