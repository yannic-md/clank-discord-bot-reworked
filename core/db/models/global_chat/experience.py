from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class GlobalChatUserStats(Base):
    """The experience and the messages of a user, across all servers and from the beginning.

    The level is not stored: it follows from `xp` (see `features.global_chat.levels.curve`).
    """

    __tablename__ = "global_chat_user_stats"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    xp: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    messages: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    """Every message of the user that was passed on - the messages themselves are only kept for a while."""
    last_xp_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    """When a message of the user last gave experience (UTC)."""


class GlobalChatUserDay(Base):
    """What a user did on one day (UTC): for the leaderboards of the last days."""

    __tablename__ = "global_chat_user_day"
    __table_args__ = (Index("ix_global_chat_user_day_day", "day"),)

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    messages: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class GlobalChatGuildDay(Base):
    """How many messages the members of a server wrote on one day (UTC): for the leaderboards of the servers."""

    __tablename__ = "global_chat_guild_day"
    __table_args__ = (Index("ix_global_chat_guild_day_day", "day"),)

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    messages: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
