from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, String, func
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.db.columns import string_enum
from core.enums.global_chat import GuildStatus, MessageDesign


class GlobalChatGuild(Base):
    """The Global-Chat of one server: the channel it runs in, the webhook the bot sends through and its state.

    One row per connected server - the row is removed when the server leaves the Global-Chat. `channel_id` is the channel
    the chat runs in; if that is a thread, `parent_channel_id` is the channel the thread belongs to (the webhook lives
    there). The webhook token is a secret: it is never logged and never shown.
    """

    __tablename__ = "global_chat_guild"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    webhook_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    webhook_token: Mapped[str] = mapped_column(String(128), nullable=False)
    invite_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[GuildStatus] = mapped_column(
        string_enum(GuildStatus), default=GuildStatus.ACTIVE, server_default=GuildStatus.ACTIVE.value, nullable=False
    )
    broken_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    parent_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    closed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    """While the admins keep the chat closed: when it opens again by itself (UTC) - `NULL` for "until they open it"."""
    closed_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    """While the admins keep the chat closed: why they said they did (shown to the users of the server)."""
    closed_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    """While the admins keep the chat closed: the pinned message in its channel that says so (unpinned when it opens)."""
    topic_template: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    """The description of the chat channel as the server wrote it, with `{user}` / `{server}` where the counters go -
    `NULL` while the server uses the description the bot writes."""
    design: Mapped[MessageDesign] = mapped_column(
        string_enum(MessageDesign),
        default=MessageDesign.CONTAINER,
        server_default=MessageDesign.CONTAINER.value,
        nullable=False,
    )
    """How the messages of the chat look on this server."""
    custom_template: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    """The templates of the server's own design (copies of what it built), one per language (`{"de": {...}}`), `NULL`
    while it has built none."""
    description: Mapped[str | None] = mapped_column(String(100), nullable=True)
    """What the server says about itself below its name in the messages of the chat - `NULL` while its admins never touched
    it (the description Discord has for it is shown then, if it has one), empty once they deleted it."""
    invite_public: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    """Whether the other servers get the invite of the server (join links) - `NULL` while the admins did not choose: then
    only a community server shows it."""
    webhook_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    """The name the server gave the webhook of its chat channel - `NULL` for the name of the bot's."""
    webhook_avatar: Mapped[bytes | None] = mapped_column(MEDIUMBLOB, nullable=True, deferred=True)
    """The picture the server gave that webhook (a small PNG), so it can be set again on a new one - `NULL` for the picture
    of the bot. Only loaded when it is asked for."""
