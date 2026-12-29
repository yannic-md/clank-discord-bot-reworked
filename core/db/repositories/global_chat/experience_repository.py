from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.experience import GlobalChatGuildDay, GlobalChatUserDay, GlobalChatUserStats


@dataclass(frozen=True, slots=True)
class UserStatsRecord:
    """The experience and the messages of a user, as stored."""

    user_id: int
    xp: int
    messages: int


@dataclass(frozen=True, slots=True)
class UserDelta:
    """What is to be added to the statistics of a user."""

    user_id: int
    xp: int = 0
    messages: int = 0
    last_xp_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class UserDayDelta:
    """What is to be added to a day of a user."""

    user_id: int
    day: date
    xp: int = 0
    messages: int = 0


@dataclass(frozen=True, slots=True)
class GuildDayDelta:
    """What is to be added to a day of a server."""

    guild_id: int
    day: date
    messages: int = 0


async def list_user_stats() -> list[UserStatsRecord]:
    """The statistics of every user who has any - the Global-Chat keeps them in memory."""
    async with async_session() as session:
        rows = await session.execute(
            select(GlobalChatUserStats.user_id, GlobalChatUserStats.xp, GlobalChatUserStats.messages)
        )
        return [UserStatsRecord(user_id, xp, messages) for user_id, xp, messages in rows]


async def add_experience(
    users: Sequence[UserDelta], user_days: Sequence[UserDayDelta], guild_days: Sequence[GuildDayDelta]
) -> None:
    """Add to the statistics of users and to the days of users and servers, all of it in one transaction. Rows that are
    not there yet are made."""
    statements: list[MySQLInsert] = []
    if users:
        stmt: MySQLInsert = mysql_insert(GlobalChatUserStats).values([asdict(delta) for delta in users])
        statements.append(
            stmt.on_duplicate_key_update(
                xp=GlobalChatUserStats.xp + stmt.inserted.xp,
                messages=GlobalChatUserStats.messages + stmt.inserted.messages,
                last_xp_at=func.coalesce(stmt.inserted.last_xp_at, GlobalChatUserStats.last_xp_at),
            )
        )
    if user_days:
        stmt = mysql_insert(GlobalChatUserDay).values([asdict(delta) for delta in user_days])
        statements.append(
            stmt.on_duplicate_key_update(
                xp=GlobalChatUserDay.xp + stmt.inserted.xp, messages=GlobalChatUserDay.messages + stmt.inserted.messages
            )
        )
    if guild_days:
        stmt = mysql_insert(GlobalChatGuildDay).values([asdict(delta) for delta in guild_days])
        statements.append(stmt.on_duplicate_key_update(messages=GlobalChatGuildDay.messages + stmt.inserted.messages))
    if not statements:
        return

    async with async_session() as session:
        for statement in statements:
            await session.execute(statement)
        await session.commit()


async def delete_days_before(cutoff: date, batch_size: int) -> int:
    """Delete up to `batch_size` days of users and as many of servers from before `cutoff`; returns how many the table
    with more of them lost (fewer than `batch_size`: nothing old is left)."""
    async with async_session() as session:
        deleted: list[int] = []
        for model in (GlobalChatUserDay, GlobalChatGuildDay):
            result: Any = await session.execute(
                delete(model).where(model.day < cutoff).with_dialect_options(mysql_limit=batch_size)
            )
            deleted.append(int(result.rowcount or 0))
        await session.commit()
        return max(deleted)
