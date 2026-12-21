from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, func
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
