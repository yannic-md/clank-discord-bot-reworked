"""add the global chat: servers, users, messages and deliveries

Revision ID: f6d4a0c37e95
Revises: e5c3f9b26d84
Create Date: 2026-12-07 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f6d4a0c37e95'
down_revision: Union[str, Sequence[str], None] = 'e5c3f9b26d84'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'global_chat_guild',
        sa.Column('guild_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('channel_id', sa.BigInteger(), nullable=False),
        sa.Column('webhook_id', sa.BigInteger(), nullable=False),
        sa.Column('webhook_token', sa.String(length=128), nullable=False),
        sa.Column('invite_code', sa.String(length=32), nullable=True),
        sa.Column(
            'status',
            sa.Enum('active', 'closed', 'broken', name='guildstatus', native_enum=False, length=16),
            server_default='active',
            nullable=False,
        ),
        sa.Column('broken_reason', sa.String(length=64), nullable=True),
        sa.Column('joined_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('guild_id'),
        sa.UniqueConstraint('channel_id'),
    )
    op.create_table(
        'global_chat_user',
        sa.Column('user_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('rules_version', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'global_chat_message',
        sa.Column('id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            'type',
            sa.Enum(
                'user', 'server_join', 'announcement', 'event', 'showcase', name='messagetype', native_enum=False, length=16
            ),
            nullable=False,
        ),
        sa.Column('author_id', sa.BigInteger(), nullable=True),
        sa.Column('origin_guild_id', sa.BigInteger(), nullable=True),
        sa.Column('origin_channel_id', sa.BigInteger(), nullable=True),
        sa.Column('origin_message_id', sa.BigInteger(), nullable=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('attachments', sa.JSON(), nullable=True),
        sa.Column('reply_to_id', sa.BigInteger(), nullable=True),
        sa.Column(
            'status',
            sa.Enum('pending', 'distributed', 'deleted', name='messagestatus', native_enum=False, length=16),
            server_default='pending',
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('edited_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('delete_reason', sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(['reply_to_id'], ['global_chat_message.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_global_chat_message_author', 'global_chat_message', ['author_id', 'created_at'])
    op.create_index('ix_global_chat_message_created', 'global_chat_message', ['created_at'])
    op.create_index('ix_global_chat_message_origin', 'global_chat_message', ['origin_message_id'])
    op.create_table(
        'global_chat_delivery',
        sa.Column('message_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('guild_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('channel_id', sa.BigInteger(), nullable=False),
        sa.Column('webhook_message_id', sa.BigInteger(), nullable=True),
        sa.Column(
            'status',
            sa.Enum('queued', 'sent', 'failed', 'skipped', name='deliverystatus', native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column('sent_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['message_id'], ['global_chat_message.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('message_id', 'guild_id'),
    )
    op.create_index('ix_global_chat_delivery_copy', 'global_chat_delivery', ['guild_id', 'webhook_message_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_global_chat_delivery_copy', table_name='global_chat_delivery')
    op.drop_table('global_chat_delivery')
    op.drop_index('ix_global_chat_message_origin', table_name='global_chat_message')
    op.drop_index('ix_global_chat_message_created', table_name='global_chat_message')
    op.drop_index('ix_global_chat_message_author', table_name='global_chat_message')
    op.drop_table('global_chat_message')
    op.drop_table('global_chat_user')
    op.drop_table('global_chat_guild')
