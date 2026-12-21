"""let the global team build the rules in the container or embed builder

Revision ID: d1b5f8a3c276
Revises: c9a3d7e2f184
Create Date: 2026-12-14 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd1b5f8a3c276'
down_revision: Union[str, Sequence[str], None] = 'c9a3d7e2f184'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('global_chat_rules', sa.Column('kind', sa.Enum('container', 'embed', name='ruleskind', native_enum=False, length=16), server_default='container', nullable=False))
    op.add_column('global_chat_rules', sa.Column('content', sa.String(length=2000), server_default='', nullable=False))
    op.drop_column('global_chat_rules', 'template_name')
    op.drop_column('global_chat_rules', 'template_id')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('global_chat_rules', sa.Column('template_id', sa.BigInteger(), nullable=True))
    op.add_column('global_chat_rules', sa.Column('template_name', sa.String(length=100), server_default='', nullable=False))
    op.drop_column('global_chat_rules', 'content')
    op.drop_column('global_chat_rules', 'kind')
