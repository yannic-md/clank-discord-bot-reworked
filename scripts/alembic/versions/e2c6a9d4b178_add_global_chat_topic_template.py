"""let a server keep its own channel description: remember the text with the counters in it

Revision ID: e2c6a9d4b178
Revises: d1b5f8a3c276
Create Date: 2026-12-15 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2c6a9d4b178'
down_revision: Union[str, Sequence[str], None] = 'd1b5f8a3c276'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('topic_template', sa.String(length=1024), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_guild', 'topic_template')
