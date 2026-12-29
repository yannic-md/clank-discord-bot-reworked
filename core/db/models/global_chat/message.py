from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.db.columns import string_enum
from core.enums.global_chat import MessageStatus, MessageType


class GlobalChatMessage(Base):
    """One message of the Global-Chat - of any type, so every message can be found and deleted again.

    The `id` is made by the bot (see `features.global_chat.common.ids`), not by the database: a message can be passed on
    without waiting for the database. The messages are kept for `RETENTION_DAYS` only.
    """

    __tablename__ = "global_chat_message"
    __table_args__ = (
        Index("ix_global_chat_message_author", "author_id", "created_at"),
        Index("ix_global_chat_message_created", "created_at"),
        Index("ix_global_chat_message_origin", "origin_message_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    type: Mapped[MessageType] = mapped_column(string_enum(MessageType), nullable=False)
    author_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    origin_guild_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    origin_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    origin_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    attachments: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    reply_to_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("global_chat_message.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[MessageStatus] = mapped_column(
        string_enum(MessageStatus),
        default=MessageStatus.PENDING,
        server_default=MessageStatus.PENDING.value,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    delete_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    xp: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0", nullable=False)
    """The experience its author gets for it - kept, so a message the team deletes can take it back."""
