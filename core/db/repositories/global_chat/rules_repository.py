from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.global_chat.rules import GlobalChatRules
from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage


@dataclass(frozen=True, slots=True)
class RulesRecord:
    """The rules in one language, as the Global-Team built them: a container, or embeds with the text of their message."""

    language: SupportedLanguage
    kind: RulesKind
    content: str
    components: list[dict[str, object]]
    """The stored component tree of the container - or the embeds (`Embed.to_dict()`)."""
    set_by: int
    updated_at: datetime


async def list_rules() -> list[RulesRecord]:
    """Every language whose rules were replaced."""
    async with async_session() as session:
        rows = await session.scalars(select(GlobalChatRules).order_by(GlobalChatRules.language))
        return [RulesRecord(row.language, row.kind, row.content, row.components, row.set_by, row.updated_at) for row in rows]


async def save_rules(record: RulesRecord) -> None:
    """Replace the rules of a language (the ones that were stored for it before are overwritten)."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GlobalChatRules).values(
            language=record.language,
            kind=record.kind,
            content=record.content,
            components=record.components,
            set_by=record.set_by,
            updated_at=record.updated_at,
        )
        await session.execute(
            stmt.on_duplicate_key_update(
                kind=stmt.inserted.kind,
                content=stmt.inserted.content,
                components=stmt.inserted.components,
                set_by=stmt.inserted.set_by,
                updated_at=stmt.inserted.updated_at,
            )
        )
        await session.commit()


async def delete_rules(language: SupportedLanguage) -> bool:
    """Show the built-in rules of a language again; `False` if they were not replaced."""
    async with async_session() as session:
        result: Any = await session.execute(delete(GlobalChatRules).where(GlobalChatRules.language == language))
        await session.commit()
        return bool(result.rowcount)
