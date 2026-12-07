"""add the template library: server templates, folders, favourites and usages

Revision ID: e5c3f9b26d84
Revises: d4b2e8a15c73
Create Date: 2026-12-02 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5c3f9b26d84'
down_revision: Union[str, Sequence[str], None] = 'd4b2e8a15c73'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TEMPLATE_TABLES: dict[str, str] = {
    'builder_embed_templates': 'embed_builder',
    'builder_container_templates': 'container_builder',
}


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'builder_template_folders',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.BigInteger(), server_default='0', nullable=False),
        sa.Column('guild_id', sa.BigInteger(), server_default='0', nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('emoji', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'guild_id', 'name', name='uq_builder_template_folder_owner_name'),
    )
    op.create_table(
        'builder_template_user_state',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('template_id', sa.BigInteger(), nullable=False),
        sa.Column('favourite', sa.Boolean(), server_default='0', nullable=False),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('user_id', 'kind', 'template_id'),
    )
    op.create_table(
        'builder_template_usages',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('template_id', sa.BigInteger(), nullable=False),
        sa.Column('guild_id', sa.BigInteger(), nullable=False),
        sa.Column('module', sa.String(length=32), nullable=False),
        sa.Column('reference', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('kind', 'template_id', 'module', 'reference', name='uq_builder_template_usage'),
    )
    op.create_index('ix_builder_template_usages_template', 'builder_template_usages', ['kind', 'template_id'])
    op.create_index('ix_builder_template_usages_guild_id', 'builder_template_usages', ['guild_id'])

    # Existing templates stay personal (`guild_id` 0) and in no folder.
    for table, prefix in TEMPLATE_TABLES.items():
        op.add_column(table, sa.Column('guild_id', sa.BigInteger(), server_default='0', nullable=False))
        op.add_column(table, sa.Column('folder_id', sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            f'fk_{prefix}_templates_folder', table, 'builder_template_folders', ['folder_id'], ['id'], ondelete='SET NULL'
        )
        op.drop_constraint(f'uq_{prefix}_template_user_name', table, type_='unique')
        op.create_unique_constraint(f'uq_{prefix}_template_owner_name', table, ['user_id', 'guild_id', 'name'])
        op.create_index(f'ix_{prefix}_templates_guild_id', table, ['guild_id'])
        op.create_index(f'ix_{prefix}_templates_folder_id', table, ['folder_id'])


def downgrade() -> None:
    """Downgrade schema.

    Templates of a server cannot be kept in the old layout (they have no user), so they are deleted.
    """
    for table, prefix in TEMPLATE_TABLES.items():
        op.execute(f'DELETE FROM {table} WHERE guild_id <> 0')
        op.drop_index(f'ix_{prefix}_templates_folder_id', table_name=table)
        op.drop_index(f'ix_{prefix}_templates_guild_id', table_name=table)
        op.drop_constraint(f'uq_{prefix}_template_owner_name', table, type_='unique')
        op.create_unique_constraint(f'uq_{prefix}_template_user_name', table, ['user_id', 'name'])
        op.drop_constraint(f'fk_{prefix}_templates_folder', table, type_='foreignkey')
        op.drop_column(table, 'folder_id')
        op.drop_column(table, 'guild_id')

    op.drop_index('ix_builder_template_usages_guild_id', table_name='builder_template_usages')
    op.drop_index('ix_builder_template_usages_template', table_name='builder_template_usages')
    op.drop_table('builder_template_usages')
    op.drop_table('builder_template_user_state')
    op.drop_table('builder_template_folders')
