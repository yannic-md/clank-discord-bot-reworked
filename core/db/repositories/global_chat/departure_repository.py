from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import literal_column, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from core.db.base import async_session
from core.db.models.global_chat.departure import GlobalChatDeparture


@dataclass(frozen=True, slots=True)
class Departure:
    """When a server left the Global-Chat (by the clock of the database), and whether that is a while ago."""

    left_at: datetime
    long_ago: bool


async def record_departure(guild_id: int) -> None:
    """Remember that a server left the Global-Chat just now (a server that left before has its time replaced)."""
    async with async_session() as session:
        stmt = mysql_insert(GlobalChatDeparture).values(guild_id=guild_id)
        await session.execute(stmt.on_duplicate_key_update(left_at=literal_column("NOW()")))
        await session.commit()


async def get_departure(guild_id: int, hours: int) -> Departure | None:
    """When a server left the Global-Chat, and whether that was at least `hours` ago; `None` if it never left."""
    async with async_session() as session:
        row: GlobalChatDeparture | None = await session.get(GlobalChatDeparture, guild_id)
        if row is None:
            return None

        found = await session.scalar(
            select(GlobalChatDeparture.guild_id).where(
                GlobalChatDeparture.guild_id == guild_id,
                GlobalChatDeparture.left_at <= literal_column(f"NOW() - INTERVAL {int(hours)} HOUR"),
            )
        )
        return Departure(row.left_at, found is not None)
