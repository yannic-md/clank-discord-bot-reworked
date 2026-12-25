"""the template of a server's own message design

Revision ID: c7e2a9f4b136
Revises: a9d4f1c7b208
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e2a9f4b136'
down_revision: Union[str, Sequence[str], None] = 'a9d4f1c7b208'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('custom_template', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_guild', 'custom_template')
