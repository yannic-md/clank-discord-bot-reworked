from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.delivery import GlobalChatDelivery
from core.db.models.global_chat.message import GlobalChatMessage
from core.enums.global_chat import DeliveryStatus, MessageDesign, MessageStatus, MessageType


@dataclass(frozen=True, slots=True)
class MessageRecord:
    """One Global-Chat message, as stored."""

    id: int
    type: MessageType
    author_id: int | None
    origin_guild_id: int | None
    origin_channel_id: int | None
    origin_message_id: int | None
    content: str
    attachments: list[dict[str, Any]] | None
    reply_to_id: int | None
    status: MessageStatus
    created_at: datetime
    edited_at: datetime | None = None
    deleted_at: datetime | None = None
    deleted_by: int | None = None
    delete_reason: str | None = None
    xp: int = 0
    """The experience the author gets for it (0: none)."""


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    """The copy of a message on one server (or what became of it, if there is none)."""

    message_id: int
    guild_id: int
    channel_id: int
    webhook_message_id: int | None
    status: DeliveryStatus
    sent_at: datetime | None = None
    design: MessageDesign = MessageDesign.CLASSIC
    status_avatar: bool = False


def _message(row: GlobalChatMessage) -> MessageRecord:
    return MessageRecord(**{field.name: getattr(row, field.name) for field in fields(MessageRecord)})


def _delivery(row: GlobalChatDelivery) -> DeliveryRecord:
    return DeliveryRecord(**{field.name: getattr(row, field.name) for field in fields(DeliveryRecord)})


def _values(record: MessageRecord | DeliveryRecord) -> dict[str, Any]:
    return {field.name: getattr(record, field.name) for field in fields(record)}


async def store_messages(records: Sequence[MessageRecord]) -> None:
    """Store new messages - the ones that were stored already stay as they are."""
    if not records:
        return

    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatMessage).values([_values(record) for record in records])
        await session.execute(stmt.on_duplicate_key_update(id=stmt.inserted.id))
        await session.commit()


async def store_deliveries(records: Sequence[DeliveryRecord]) -> None:
    """Store what became of the copies of messages (a copy that was stored before is replaced)."""
    if not records:
        return

    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatDelivery).values([_values(record) for record in records])
        await session.execute(
            stmt.on_duplicate_key_update(
                channel_id=stmt.inserted.channel_id,
                webhook_message_id=stmt.inserted.webhook_message_id,
                status=stmt.inserted.status,
                sent_at=stmt.inserted.sent_at,
                design=stmt.inserted.design,
                status_avatar=stmt.inserted.status_avatar,
            )
        )
        await session.commit()


async def set_messages_status(message_ids: Sequence[int], status: MessageStatus) -> None:
    """Move messages to another state (a deleted message keeps its state: use `record_deletion`)."""
    if not message_ids:
        return

    async with async_session() as session:
        await session.execute(
            update(GlobalChatMessage)
            .where(GlobalChatMessage.id.in_(message_ids), GlobalChatMessage.status != MessageStatus.DELETED)
            .values(status=status)
        )
        await session.commit()


async def record_edit(message_id: int, content: str, edited_at: datetime) -> None:
    """Replace the text of a message and remember when it was edited."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatMessage).where(GlobalChatMessage.id == message_id).values(content=content, edited_at=edited_at)
        )
        await session.commit()


async def record_deletion(message_id: int, deleted_by: int | None, reason: str | None, deleted_at: datetime) -> None:
    """Mark a message as deleted, by whom and why. The row stays (until it is too old) so the delete can be traced."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatMessage)
            .where(GlobalChatMessage.id == message_id)
            .values(status=MessageStatus.DELETED, deleted_at=deleted_at, deleted_by=deleted_by, delete_reason=reason)
        )
        await session.commit()


async def get_message(message_id: int) -> MessageRecord | None:
    """A message by its ID, or `None` if there is none (it may be deleted by the retention)."""
    async with async_session() as session:
        row: GlobalChatMessage | None = await session.get(GlobalChatMessage, message_id)
        return _message(row) if row is not None else None


async def previous_message(message_id: int) -> MessageRecord | None:
    """The message of the chat that came right before another one, deleted ones left out (IDs grow with time)."""
    async with async_session() as session:
        row: GlobalChatMessage | None = await session.scalar(
            select(GlobalChatMessage)
            .where(GlobalChatMessage.id < message_id, GlobalChatMessage.status != MessageStatus.DELETED)
            .order_by(GlobalChatMessage.id.desc())
            .limit(1)
        )
        return _message(row) if row is not None else None


async def get_message_by_copy(guild_id: int, webhook_message_id: int) -> MessageRecord | None:
    """The Global-Chat message that the copy with this Discord message ID on this server belongs to."""
    async with async_session() as session:
        row: GlobalChatMessage | None = await session.scalar(
            select(GlobalChatMessage)
            .join(GlobalChatDelivery, GlobalChatDelivery.message_id == GlobalChatMessage.id)
            .where(GlobalChatDelivery.guild_id == guild_id, GlobalChatDelivery.webhook_message_id == webhook_message_id)
        )
        return _message(row) if row is not None else None


async def get_deliveries(message_id: int) -> list[DeliveryRecord]:
    """All the copies of a message that are stored."""
    async with async_session() as session:
        rows = await session.scalars(
            select(GlobalChatDelivery)
            .where(GlobalChatDelivery.message_id == message_id)
            .order_by(GlobalChatDelivery.guild_id)
        )
        return [_delivery(row) for row in rows]


async def get_copy_ids(guild_id: int, message_ids: Sequence[int]) -> dict[int, int]:
    """The Discord message IDs of the copies that some messages have on one server (a message that has no copy there is
    left out) - one query for all of them."""
    if not message_ids:
        return {}

    async with async_session() as session:
        rows = await session.execute(
            select(GlobalChatDelivery.message_id, GlobalChatDelivery.webhook_message_id).where(
                GlobalChatDelivery.guild_id == guild_id,
                GlobalChatDelivery.message_id.in_(message_ids),
                GlobalChatDelivery.webhook_message_id.is_not(None),
            )
        )
        return {message_id: copy_id for message_id, copy_id in rows if copy_id is not None}


async def last_message_of_user(author_id: int) -> MessageRecord | None:
    """The last message of a user that was passed on completely (one that still waits in the queue is not counted)."""
    async with async_session() as session:
        row: GlobalChatMessage | None = await session.scalar(
            select(GlobalChatMessage)
            .where(GlobalChatMessage.author_id == author_id, GlobalChatMessage.status == MessageStatus.DISTRIBUTED)
            .order_by(GlobalChatMessage.created_at.desc(), GlobalChatMessage.id.desc())
            .limit(1)
        )
        return _message(row) if row is not None else None


async def messages_of_user(author_id: int, limit: int) -> list[MessageRecord]:
    """The latest messages of a user that are not deleted, the newest first."""
    async with async_session() as session:
        rows = await session.scalars(
            select(GlobalChatMessage)
            .where(GlobalChatMessage.author_id == author_id, GlobalChatMessage.status != MessageStatus.DELETED)
            .order_by(GlobalChatMessage.created_at.desc(), GlobalChatMessage.id.desc())
            .limit(limit)
        )
        return [_message(row) for row in rows]


async def recent_messages(limit: int) -> list[MessageRecord]:
    """The latest messages of the whole chat that are not deleted, the newest first."""
    async with async_session() as session:
        rows = await session.scalars(
            select(GlobalChatMessage)
            .where(GlobalChatMessage.status != MessageStatus.DELETED)
            .order_by(GlobalChatMessage.created_at.desc(), GlobalChatMessage.id.desc())
            .limit(limit)
        )
        return [_message(row) for row in rows]


async def pending_messages() -> list[MessageRecord]:
    """The messages that were not passed on completely (the bot stopped before it was done), oldest first."""
    async with async_session() as session:
        rows = await session.scalars(
            select(GlobalChatMessage).where(GlobalChatMessage.status == MessageStatus.PENDING).order_by(GlobalChatMessage.id)
        )
        return [_message(row) for row in rows]


async def delete_messages_older_than(cutoff: datetime, batch_size: int) -> int:
    """Delete up to `batch_size` messages from before `cutoff` (their copies go with them); returns how many."""
    async with async_session() as session:
        result: Any = await session.execute(
            delete(GlobalChatMessage)
            .where(GlobalChatMessage.created_at < cutoff)
            .with_dialect_options(mysql_limit=batch_size)
        )
        await session.commit()
        return int(result.rowcount or 0)


async def count_messages_since(since: datetime) -> int:
    """How many messages of users were written since `since` (the deleted ones do not count)."""
    async with async_session() as session:
        counted = await session.scalar(
            select(func.count())
            .select_from(GlobalChatMessage)
            .where(
                GlobalChatMessage.type == MessageType.USER,
                GlobalChatMessage.status != MessageStatus.DELETED,
                GlobalChatMessage.created_at >= since,
            )
        )
        return int(counted or 0)
