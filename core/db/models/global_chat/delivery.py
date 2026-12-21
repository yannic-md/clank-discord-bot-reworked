from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.db.columns import string_enum
from core.enums.global_chat import DeliveryStatus


class GlobalChatDelivery(Base):
    """The copy of a Global-Chat message on one connected server (the message the webhook sent there).

    Every server has its own Discord message ID for a message, so a copy is found by `(guild_id, webhook_message_id)` -
    that resolves a message ID or a jump link of any server to the Global-Chat message. A delivery is stored when it
    is final (`sent`, `failed` or `skipped`); what is still waiting only lives in the queue.
    """

    __tablename__ = "global_chat_delivery"
    __table_args__ = (Index("ix_global_chat_delivery_copy", "guild_id", "webhook_message_id"),)

    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("global_chat_message.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    webhook_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[DeliveryStatus] = mapped_column(string_enum(DeliveryStatus), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
