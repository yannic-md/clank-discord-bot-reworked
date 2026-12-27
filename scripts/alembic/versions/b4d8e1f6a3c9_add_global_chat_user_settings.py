"""the settings of a Global-Chat user: nickname, profile link and mention messages

Revision ID: b4d8e1f6a3c9
Revises: c7e2a9f4b136
Create Date: 2026-12-25 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4d8e1f6a3c9'
down_revision: Union[str, Sequence[str], None] = 'c7e2a9f4b136'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    table = 'global_chat_user'
    op.add_column(table, sa.Column('nickname', sa.String(32), nullable=True))
    op.add_column(table, sa.Column('nickname_key', sa.String(128, collation='utf8mb4_bin'), nullable=True))
    op.add_column(table, sa.Column('nickname_locked', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(table, sa.Column('nickname_changed_at', sa.DateTime(), nullable=True))
    op.add_column(table, sa.Column('profile_link', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column(table, sa.Column('mention_dm', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.create_unique_constraint('uq_global_chat_user_nickname_key', table, ['nickname_key'])


def downgrade() -> None:
    """Downgrade schema."""
    table = 'global_chat_user'
    op.drop_constraint('uq_global_chat_user_nickname_key', table, type_='unique')
    for column in ('mention_dm', 'profile_link', 'nickname_changed_at', 'nickname_locked', 'nickname_key', 'nickname'):
        op.drop_column(table, column)
