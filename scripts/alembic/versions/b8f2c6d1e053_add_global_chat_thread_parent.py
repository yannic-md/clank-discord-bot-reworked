"""let the global chat run in a thread: remember the channel the thread belongs to

Revision ID: b8f2c6d1e053
Revises: a7e1b5c09d42
Create Date: 2026-12-09 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8f2c6d1e053'
down_revision: Union[str, Sequence[str], None] = 'a7e1b5c09d42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('parent_channel_id', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_guild', 'parent_channel_id')
