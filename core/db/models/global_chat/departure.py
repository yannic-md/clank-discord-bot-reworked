from datetime import datetime

from sqlalchemy import BigInteger, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class GlobalChatDeparture(Base):
    """When a server last left the Global-Chat - the row of the server itself is deleted then, so this is what remembers it.

    It tells whether a server that sets the chat up again was away long enough to be announced as a new server again.
    The time is the one of the database (like `GlobalChatGuild.joined_at`, which it is compared with).
    """

    __tablename__ = "global_chat_departure"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    left_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
