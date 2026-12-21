"""let the admins close the global chat for a while and say why: when it opens again, and the reason

Revision ID: a4b8c1d6e302
Revises: f3a7b0e5c291
Create Date: 2026-12-15 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4b8c1d6e302'
down_revision: Union[str, Sequence[str], None] = 'f3a7b0e5c291'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('closed_until', sa.DateTime(), nullable=True))
    op.add_column('global_chat_guild', sa.Column('closed_reason', sa.String(length=200), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_guild', 'closed_reason')
    op.drop_column('global_chat_guild', 'closed_until')
