from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, func, true
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class GlobalChatUser(Base):
    """What the Global-Chat knows about one user, across all servers.

    Written once the user accepted the rules; the settings of a user (name, privacy) are added to this model later.
    """

    __tablename__ = "global_chat_user"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rules_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    status_avatar: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    """Whether the picture of the user shows their online status (a user can switch it off)."""
