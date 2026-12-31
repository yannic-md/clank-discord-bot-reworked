from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.discord_api.limits import MAX_DISPLAY_NAME


class GlobalChatUser(Base):
    """What the Global-Chat knows about one user, across all servers.

    Written once the user accepted the rules or changed one of the settings (in `/global-chat`).
    """

    __tablename__ = "global_chat_user"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rules_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    status_avatar: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    """Whether the picture of the user shows their online status (a user can switch it off)."""
    nickname: Mapped[str | None] = mapped_column(String(MAX_DISPLAY_NAME), nullable=True)
    """The name the user is shown with instead of their Discord display name."""
    nickname_key: Mapped[str | None] = mapped_column(String(128, collation="utf8mb4_bin"), nullable=True, unique=True)
    """`nickname` as it is compared (see `nicknames.nickname_key`): a nickname belongs to one user only."""
    nickname_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    """The Global-Team set or locked the nickname: the user cannot change it."""
    nickname_changed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    """When the user last chose a nickname (UTC): the next one has to wait."""
    profile_link: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    """Whether the name of the user links to their Discord profile."""
    mention_dm: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    """Whether the user is told by direct message when somebody mentions them."""
    card_colour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """The colour the user chose for their level card (`0xRRGGBB`), `NULL` for the one of their rank."""
    message_colour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """The colour the user chose for the bar of their messages (`0xRRGGBB`), `NULL` for the one of their rank."""
    rank_name: Mapped[str | None] = mapped_column(String(20), nullable=True)
    """What the user calls their rank (a perk of the Legend), `NULL` for the name of the rank."""
