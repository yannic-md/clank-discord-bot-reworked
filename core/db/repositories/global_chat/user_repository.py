from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.user import GlobalChatUser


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


async def list_status_avatar_opt_outs() -> list[int]:
    """The users who do not want their online status on their picture - the Global-Chat keeps them in memory."""
    async with async_session() as session:
        rows = await session.scalars(select(GlobalChatUser.user_id).where(GlobalChatUser.status_avatar.is_(False)))
        return list(rows)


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
