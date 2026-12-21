"""let the global team replace the rules of the global chat with a server template

Revision ID: c9a3d7e2f184
Revises: b8f2c6d1e053
Create Date: 2026-12-14 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9a3d7e2f184'
down_revision: Union[str, Sequence[str], None] = 'b8f2c6d1e053'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'global_chat_rules',
        sa.Column('language', sa.Enum('de', 'en', name='supportedlanguage', native_enum=False, length=8), autoincrement=False, nullable=False),
        sa.Column('template_name', sa.String(length=100), nullable=False),
        sa.Column('template_id', sa.BigInteger(), nullable=True),
        sa.Column('components', sa.JSON(), nullable=False),
        sa.Column('set_by', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('language'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('global_chat_rules')
