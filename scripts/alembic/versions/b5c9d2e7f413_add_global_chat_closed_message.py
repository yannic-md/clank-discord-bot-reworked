"""remember the pinned message that says a global chat is closed, to unpin it when the chat opens

Revision ID: b5c9d2e7f413
Revises: a4b8c1d6e302
Create Date: 2026-12-15 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5c9d2e7f413'
down_revision: Union[str, Sequence[str], None] = 'a4b8c1d6e302'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('closed_message_id', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_guild', 'closed_message_id')
