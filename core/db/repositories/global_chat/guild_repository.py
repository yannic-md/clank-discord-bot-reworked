from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.guild import GlobalChatGuild
from core.enums.global_chat import GuildStatus, MessageDesign
from core.enums.language import SupportedLanguage


@dataclass(frozen=True, slots=True)
class GuildRecord:
    """The Global-Chat of one server, as stored. The webhook token is a secret and never part of a `repr`."""

    guild_id: int
    channel_id: int
    webhook_id: int
    webhook_token: str = field(repr=False)
    invite_code: str | None
    status: GuildStatus
    broken_reason: str | None
    joined_at: datetime
    parent_channel_id: int | None = None
    topic_template: str | None = None
    closed_until: datetime | None = None
    closed_reason: str | None = None
    closed_message_id: int | None = None
    design: MessageDesign = MessageDesign.CONTAINER
    custom_template: dict[str, Any] | None = None
    description: str | None = None
    invite_public: bool | None = None
    webhook_name: str | None = None


def _record(row: GlobalChatGuild) -> GuildRecord:
    return GuildRecord(
        row.guild_id,
        row.channel_id,
        row.webhook_id,
        row.webhook_token,
        row.invite_code,
        row.status,
        row.broken_reason,
        row.joined_at,
        row.parent_channel_id,
        row.topic_template,
        row.closed_until,
        row.closed_reason,
        row.closed_message_id,
        row.design,
        row.custom_template,
        row.description,
        row.invite_public,
        row.webhook_name,
    )


async def list_guilds() -> list[GuildRecord]:
    """Every server that is connected to the Global-Chat, whatever its state."""
    async with async_session() as session:
        rows = await session.scalars(select(GlobalChatGuild).order_by(GlobalChatGuild.guild_id))
        return [_record(row) for row in rows]


async def get_guild(guild_id: int) -> GuildRecord | None:
    """The Global-Chat of a server, or `None` if the server is not connected."""
    async with async_session() as session:
        row: GlobalChatGuild | None = await session.get(GlobalChatGuild, guild_id)
        return _record(row) if row is not None else None


async def save_guild(
    guild_id: int,
    channel_id: int,
    webhook_id: int,
    webhook_token: str,
    invite_code: str | None,
    parent_channel_id: int | None = None,
) -> None:
    """Connect a server (or move its chat): the server is active afterwards, and keeps the time it joined at.

    `parent_channel_id` is the channel a thread belongs to (`None` if the chat runs in a channel).
    """
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatGuild).values(
            guild_id=guild_id,
            channel_id=channel_id,
            webhook_id=webhook_id,
            webhook_token=webhook_token,
            invite_code=invite_code,
            status=GuildStatus.ACTIVE,
            parent_channel_id=parent_channel_id,
        )
        await session.execute(
            stmt.on_duplicate_key_update(
                channel_id=stmt.inserted.channel_id,
                webhook_id=stmt.inserted.webhook_id,
                webhook_token=stmt.inserted.webhook_token,
                invite_code=stmt.inserted.invite_code,
                status=stmt.inserted.status,
                broken_reason=None,
                closed_until=None,
                closed_reason=None,
                closed_message_id=None,
                parent_channel_id=stmt.inserted.parent_channel_id,
            )
        )
        await session.commit()


async def set_guild_status(
    guild_id: int,
    status: GuildStatus,
    broken_reason: str | None = None,
    closed_until: datetime | None = None,
    closed_reason: str | None = None,
) -> bool:
    """Change the state of a server; `False` if it is not connected.

    `broken_reason` is only kept for `BROKEN`, `closed_until` (when the chat opens again by itself) and `closed_reason` (why
    the admins closed it) only for `CLOSED`. The message that says the chat is closed is not touched while it stays closed,
    and forgotten otherwise (see `set_guild_closed_message`).
    """
    closed: bool = status is GuildStatus.CLOSED
    values: dict[str, Any] = {
        "status": status,
        "broken_reason": broken_reason if status is GuildStatus.BROKEN else None,
        "closed_until": closed_until if closed else None,
        "closed_reason": closed_reason if closed else None,
    }
    if not closed:
        values["closed_message_id"] = None
    async with async_session() as session:
        result: Any = await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(**values)
        )
        await session.commit()
        return bool(result.rowcount)


async def set_guild_closed_message(guild_id: int, message_id: int | None) -> None:
    """Store the pinned message of a closed chat that says why and until when (`None`: there is none)."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(closed_message_id=message_id)
        )
        await session.commit()


async def set_guild_design(guild_id: int, design: MessageDesign) -> None:
    """Store the design the server gets the messages of the chat in."""
    async with async_session() as session:
        await session.execute(update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(design=design))
        await session.commit()


async def set_guild_custom_design(
    guild_id: int, design: MessageDesign, language: SupportedLanguage, template: dict[str, Any]
) -> None:
    """Store the server's own design for `language`: its template (those of the other languages stay) and the design that
    shows it."""
    async with async_session() as session:
        # (locked, so that two templates stored at the same time do not undo each other)
        row: GlobalChatGuild | None = await session.get(GlobalChatGuild, guild_id, with_for_update=True)
        if row is None:
            return
        row.custom_template = {**(row.custom_template or {}), language.value: template}
        row.design = design
        await session.commit()


async def set_guild_invite(guild_id: int, invite_code: str | None) -> None:
    """Store the permanent invite of a server."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(invite_code=invite_code)
        )
        await session.commit()


async def set_guild_topic_template(guild_id: int, template: str | None) -> None:
    """Store the description of the chat channel as the server wrote it (`None`: the bot writes its own again)."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(topic_template=template)
        )
        await session.commit()


async def set_guild_description(guild_id: int, description: str | None) -> None:
    """Store what a server says about itself (`None`: never touched, empty: deleted - nothing is shown then)."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(description=description)
        )
        await session.commit()


async def set_guild_invite_public(guild_id: int, public: bool) -> None:
    """Store whether the admins let the other servers have the invite of the server."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id).values(invite_public=public)
        )
        await session.commit()


async def set_guild_webhook_identity(guild_id: int, name: str | None, avatar: bytes | None) -> None:
    """Store the name and the picture the server gave the webhook of its chat (`None`: those of the bot)."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatGuild)
            .where(GlobalChatGuild.guild_id == guild_id)
            .values(webhook_name=name, webhook_avatar=avatar)
        )
        await session.commit()


async def get_guild_webhook_avatar(guild_id: int) -> bytes | None:
    """The picture the server gave the webhook of its chat, `None` if it has that of the bot."""
    async with async_session() as session:
        return await session.scalar(select(GlobalChatGuild.webhook_avatar).where(GlobalChatGuild.guild_id == guild_id))


async def delete_guild(guild_id: int) -> bool:
    """Disconnect a server; `False` if it was not connected."""
    async with async_session() as session:
        result: Any = await session.execute(delete(GlobalChatGuild).where(GlobalChatGuild.guild_id == guild_id))
        await session.commit()
        return bool(result.rowcount)
