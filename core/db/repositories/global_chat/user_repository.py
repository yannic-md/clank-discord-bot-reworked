from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert
from sqlalchemy.exc import IntegrityError

from core.db.base import async_session
from core.db.models.global_chat.user import GlobalChatUser


class UserToggle(StrEnum):
    """The settings of a user that are on or off; the values are the names of the columns."""

    PROFILE_LINK = "profile_link"
    STATUS_AVATAR = "status_avatar"
    MENTION_DM = "mention_dm"


@dataclass(frozen=True, slots=True)
class UserSettings:
    """The settings of a user; without any argument but the ID those of somebody who never changed one."""

    user_id: int
    nickname: str | None = None
    nickname_locked: bool = False
    nickname_changed_at: datetime | None = None
    profile_link: bool = True
    status_avatar: bool = True
    mention_dm: bool = True
    card_colour: int | None = None
    message_colour: int | None = None
    rank_name: str | None = None


@dataclass(frozen=True, slots=True)
class UserRecord:
    """What the Global-Chat knows about a user who accepted its rules."""

    user_id: int
    verified_at: datetime
    rules_version: int


async def list_verified_users() -> list[UserRecord]:
    """Every user who accepted the rules - the Global-Chat keeps them in memory."""
    async with async_session() as session:
        rows = await session.scalars(select(GlobalChatUser).where(GlobalChatUser.verified_at.is_not(None)))
        return [UserRecord(row.user_id, row.verified_at, row.rules_version) for row in rows if row.verified_at is not None]


async def list_user_settings() -> list[UserSettings]:
    """The users who changed one of their settings - the Global-Chat keeps them in memory."""
    changed = or_(
        GlobalChatUser.nickname.is_not(None),
        GlobalChatUser.nickname_locked.is_(True),
        GlobalChatUser.nickname_changed_at.is_not(None),
        GlobalChatUser.profile_link.is_(False),
        GlobalChatUser.status_avatar.is_(False),
        GlobalChatUser.mention_dm.is_(False),
        GlobalChatUser.card_colour.is_not(None),
        GlobalChatUser.message_colour.is_not(None),
        GlobalChatUser.rank_name.is_not(None),
    )
    async with async_session() as session:
        rows = await session.scalars(select(GlobalChatUser).where(changed))
        return [
            UserSettings(
                row.user_id,
                row.nickname,
                row.nickname_locked,
                row.nickname_changed_at,
                row.profile_link,
                row.status_avatar,
                row.mention_dm,
                row.card_colour,
                row.message_colour,
                row.rank_name,
            )
            for row in rows
        ]


async def set_user_toggle(user_id: int, toggle: UserToggle, enabled: bool) -> None:
    """Switch one of the settings of a user on or off."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatUser).values({"user_id": user_id, toggle.value: enabled})
        await session.execute(stmt.on_duplicate_key_update({toggle.value: stmt.inserted[toggle.value]}))
        await session.commit()


async def _set_value(user_id: int, column: str, value: int | str | None) -> None:
    """Remember one of the things a user chose."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatUser).values({"user_id": user_id, column: value})
        await session.execute(stmt.on_duplicate_key_update({column: stmt.inserted[column]}))
        await session.commit()


async def set_user_card_colour(user_id: int, colour: int | None) -> None:
    """Remember the colour of the level card of a user (`None`: the one of their rank)."""
    await _set_value(user_id, "card_colour", colour)


async def set_user_message_colour(user_id: int, colour: int | None) -> None:
    """Remember the colour of the bar of the messages of a user (`None`: the one of their rank)."""
    await _set_value(user_id, "message_colour", colour)


async def set_user_rank_name(user_id: int, name: str | None) -> None:
    """Remember what a user calls their rank (`None`: the name of the rank)."""
    await _set_value(user_id, "rank_name", name)


async def set_user_nickname(user_id: int, nickname: str, key: str, changed_at: datetime) -> bool:
    """Give a user the nickname `nickname`; `False` if `key` is the one of somebody else."""
    async with async_session() as session:
        # the row first, without the name: an insert that updates on a duplicate would also update on a duplicate *name*,
        # and that would be the row of somebody else
        stmt: MySQLInsert = mysql_insert(GlobalChatUser).values(user_id=user_id)
        await session.execute(stmt.on_duplicate_key_update(user_id=stmt.inserted.user_id))
        try:
            await session.execute(
                update(GlobalChatUser)
                .where(GlobalChatUser.user_id == user_id)
                .values(nickname=nickname, nickname_key=key, nickname_changed_at=changed_at)
            )
            await session.commit()
        except IntegrityError:
            return False
    return True


async def reset_user_nickname(user_id: int) -> None:
    """Take the nickname of a user away (when they may choose the next one stays as it was)."""
    async with async_session() as session:
        await session.execute(
            update(GlobalChatUser).where(GlobalChatUser.user_id == user_id).values(nickname=None, nickname_key=None)
        )
        await session.commit()


async def verify_user(user_id: int, rules_version: int, verified_at: datetime) -> None:
    """Remember that the user accepted the rules of `rules_version` (again)."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatUser).values(
            user_id=user_id, verified_at=verified_at, rules_version=rules_version
        )
        await session.execute(
            stmt.on_duplicate_key_update(verified_at=stmt.inserted.verified_at, rules_version=stmt.inserted.rules_version)
        )
        await session.commit()
