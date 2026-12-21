from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.counter import GlobalChatCounter

MESSAGES_TOTAL: str = "messages_total"
"""Every message that was passed on, from the beginning - the messages themselves are only kept for `RETENTION_DAYS`."""


async def add_to_counter(name: str, amount: int) -> None:
    """Count `amount` more in the counter `name` (it is created at 0 first if it does not exist)."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatCounter).values(name=name, value=amount)
        await session.execute(stmt.on_duplicate_key_update(value=GlobalChatCounter.value + stmt.inserted.value))
        await session.commit()


async def get_counter(name: str) -> int:
    """The value of a counter (0 if it was never counted)."""
    async with async_session() as session:
        row: GlobalChatCounter | None = await session.get(GlobalChatCounter, name)
        return int(row.value) if row is not None else 0
