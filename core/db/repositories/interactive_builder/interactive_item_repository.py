from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from core.db.base import async_session
from core.db.models.interactive_builder.interactive_item import InteractiveItem, InteractiveItemUse


@dataclass(frozen=True, slots=True)
class InteractiveItemRecord:
    """A stored item, decoupled from the ORM model and from discord.py.

    `config_data` is the raw JSON payload; converting it to/from the interactive builder's
    data model is the feature layer's job.
    """

    id: int
    guild_id: int
    creator_id: int
    channel_id: int | None
    message_id: int | None
    kind: str
    config_data: dict[str, object]


def _to_record(row: InteractiveItem) -> InteractiveItemRecord:
    """Convert a database row into a record; a malformed `config` column counts as empty."""
    # `config` is a JSON column: a hand-edited or corrupted row could hold something other
    # than the expected object. Anything that is not a dict is treated as "empty config".
    stored: object = row.config
    return InteractiveItemRecord(
        id=row.id,
        guild_id=row.guild_id,
        creator_id=row.creator_id,
        channel_id=row.channel_id,
        message_id=row.message_id,
        kind=row.kind,
        config_data=dict(stored) if isinstance(stored, dict) else {},
    )


async def create_item(
    guild_id: int, creator_id: int, kind: str, config_data: dict[str, object], channel_id: int | None = None
) -> int:
    """Insert a new item that is not attached to a message yet and return its id."""
    async with async_session() as session:
        row = InteractiveItem(guild_id=guild_id, creator_id=creator_id, channel_id=channel_id, kind=kind, config=config_data)
        session.add(row)
        await session.commit()
        return row.id


async def get_item(item_id: int) -> InteractiveItemRecord | None:
    """The item with this id, or `None` if it does not exist (any more)."""
    async with async_session() as session:
        row = await session.get(InteractiveItem, item_id)
        return _to_record(row) if row is not None else None


async def get_items(item_ids: Collection[int]) -> list[InteractiveItemRecord]:
    """The items with these ids that exist, ordered by id."""
    if not item_ids:
        return []

    async with async_session() as session:
        rows = await session.scalars(
            select(InteractiveItem).where(InteractiveItem.id.in_(item_ids)).order_by(InteractiveItem.id)
        )
        return [_to_record(row) for row in rows]


async def list_items_for_message(message_id: int) -> list[InteractiveItemRecord]:
    """Every item attached to a message, ordered by id."""
    async with async_session() as session:
        rows = await session.scalars(
            select(InteractiveItem).where(InteractiveItem.message_id == message_id).order_by(InteractiveItem.id)
        )
        return [_to_record(row) for row in rows]


async def update_item_config(item_id: int, config_data: dict[str, object]) -> None:
    """Replace the config of an item; a no-op if it does not exist."""
    async with async_session() as session:
        await session.execute(update(InteractiveItem).where(InteractiveItem.id == item_id).values(config=config_data))
        await session.commit()


async def attach_items_to_message(item_ids: Collection[int], channel_id: int, message_id: int) -> None:
    """Record which message the items ended up on, once it has been sent."""
    if not item_ids:
        return

    async with async_session() as session:
        await session.execute(
            update(InteractiveItem)
            .where(InteractiveItem.id.in_(item_ids))
            .values(channel_id=channel_id, message_id=message_id)
        )
        await session.commit()


async def delete_items(item_ids: Collection[int]) -> None:
    """Remove items by id (their recorded uses go with them); ids that do not exist are ignored."""
    if not item_ids:
        return

    async with async_session() as session:
        await session.execute(delete(InteractiveItem).where(InteractiveItem.id.in_(item_ids)))
        await session.commit()


async def delete_items_for_messages(message_ids: Collection[int]) -> None:
    """Remove every item attached to any of these messages."""
    if not message_ids:
        return

    async with async_session() as session:
        await session.execute(delete(InteractiveItem).where(InteractiveItem.message_id.in_(message_ids)))
        await session.commit()


async def delete_items_for_channel(channel_id: int) -> None:
    """Remove every item attached to messages of this channel (or thread)."""
    async with async_session() as session:
        await session.execute(delete(InteractiveItem).where(InteractiveItem.channel_id == channel_id))
        await session.commit()


async def delete_items_for_guild(guild_id: int) -> None:
    """Remove every item of a guild, e.g. after the bot was removed from it."""
    async with async_session() as session:
        await session.execute(delete(InteractiveItem).where(InteractiveItem.guild_id == guild_id))
        await session.commit()


@dataclass(frozen=True, slots=True)
class StoredMessage:
    """A message that stored items are attached to - wherever it is."""

    guild_id: int
    channel_id: int
    message_id: int


async def list_stored_guild_ids() -> list[int]:
    """The id of every guild that has stored items, once."""
    async with async_session() as session:
        rows = await session.scalars(select(InteractiveItem.guild_id).distinct().order_by(InteractiveItem.guild_id))
        return list(rows)


async def list_stored_messages() -> list[StoredMessage]:
    """Every message that has stored items attached, once, ordered by guild, channel and message - so that the messages of
    one channel follow each other. Items that were never attached to a message have none to list."""
    async with async_session() as session:
        rows = await session.execute(
            select(InteractiveItem.guild_id, InteractiveItem.channel_id, InteractiveItem.message_id)
            .where(InteractiveItem.channel_id.is_not(None), InteractiveItem.message_id.is_not(None))
            .distinct()
            .order_by(InteractiveItem.guild_id, InteractiveItem.channel_id, InteractiveItem.message_id)
        )
        messages: list[StoredMessage] = []
        for guild_id, channel_id, message_id in rows:
            if channel_id is None or message_id is None:  # the query leaves these out already
                continue
            messages.append(StoredMessage(guild_id, channel_id, message_id))
        return messages


async def delete_unattached_items(older_than: timedelta) -> int:
    """Remove the items that never got a message - created more than `older_than` ago, so that those of a message that is
    being sent right now are left alone - and return how many there were. The age is measured by the clock of the
    database, which also stamped them."""
    async with async_session() as session:
        now = await session.scalar(select(func.now()))
        assert now is not None  # the database always has a clock
        result = await session.execute(
            delete(InteractiveItem).where(
                InteractiveItem.message_id.is_(None), InteractiveItem.created_at < now - older_than
            )
        )
        await session.commit()
        return int(result.rowcount)  # type: ignore[attr-defined]


async def reserve_use(item_id: int, option_key: str, user_id: int) -> bool:
    """Atomically record that the user uses the item (option) for the first time.

    Returns:
        bool: `True` if this call recorded the use, `False` if the user had already used it.
    """
    async with async_session() as session:
        stmt = (
            mysql_insert(InteractiveItemUse)
            .values(item_id=item_id, option_key=option_key, user_id=user_id)
            .prefix_with("IGNORE")
        )
        result = await session.execute(stmt)
        await session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]


async def has_used(item_id: int, option_key: str, user_id: int) -> bool:
    """Whether the user has already used the item (option) - without counting a use."""
    async with async_session() as session:
        found = await session.scalar(
            select(InteractiveItemUse.user_id).where(
                InteractiveItemUse.item_id == item_id,
                InteractiveItemUse.option_key == option_key,
                InteractiveItemUse.user_id == user_id,
            )
        )
        return found is not None


async def release_use(item_id: int, option_key: str, user_id: int) -> None:
    """Undo a `reserve_use`, e.g. because the actions behind it failed."""
    async with async_session() as session:
        await session.execute(
            delete(InteractiveItemUse).where(
                InteractiveItemUse.item_id == item_id,
                InteractiveItemUse.option_key == option_key,
                InteractiveItemUse.user_id == user_id,
            )
        )
        await session.commit()


async def reset_uses(item_id: int) -> None:
    """Forget who has already used an item, so everyone may use it once more."""
    async with async_session() as session:
        await session.execute(delete(InteractiveItemUse).where(InteractiveItemUse.item_id == item_id))
        await session.commit()
