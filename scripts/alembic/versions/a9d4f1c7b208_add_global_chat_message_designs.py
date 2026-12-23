"""message designs per server (and per copy) and the status on the pictures of users

Revision ID: a9d4f1c7b208
Revises: b5c9d2e7f413
Create Date: 2026-12-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9d4f1c7b208'
down_revision: Union[str, Sequence[str], None] = 'b5c9d2e7f413'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_guild', sa.Column('design', sa.String(length=16), server_default='container', nullable=False))
    # every copy that was sent before this is an embed
    op.add_column('global_chat_delivery', sa.Column('design', sa.String(length=16), server_default='classic', nullable=False))
    op.add_column(
        'global_chat_delivery', sa.Column('status_avatar', sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column('global_chat_user', sa.Column('status_avatar', sa.Boolean(), server_default=sa.true(), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('global_chat_user', 'status_avatar')
    op.drop_column('global_chat_delivery', 'status_avatar')
    op.drop_column('global_chat_delivery', 'design')
    op.drop_column('global_chat_guild', 'design')
