from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class GlobalChatCounter(Base):
    """A running total of the Global-Chat that must survive the retention of the messages (e.g. all messages ever sent)."""

    __tablename__ = "global_chat_counter"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
