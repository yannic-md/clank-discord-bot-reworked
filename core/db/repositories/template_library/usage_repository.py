from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.template_library.template_usage import TemplateUsage


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """One place that keeps a snapshot of a template."""

    id: int
    kind: str
    template_id: int
    guild_id: int
    module: str
    reference: str


async def record_usage(kind: str, template_id: int, guild_id: int, module: str, reference: str) -> None:
    """Remember that `module` keeps a snapshot of the template at `reference`. Doing it twice changes nothing."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(TemplateUsage).values(
            kind=kind, template_id=template_id, guild_id=guild_id, module=module, reference=reference
        )
        await session.execute(stmt.on_duplicate_key_update(guild_id=stmt.inserted.guild_id))
        await session.commit()


async def list_usages(kind: str, template_id: int) -> list[UsageRecord]:
    """The places that keep a snapshot of the template."""
    async with async_session() as session:
        rows = await session.scalars(
            select(TemplateUsage)
            .where(TemplateUsage.kind == kind, TemplateUsage.template_id == template_id)
            .order_by(TemplateUsage.id)
        )
        return [UsageRecord(row.id, row.kind, row.template_id, row.guild_id, row.module, row.reference) for row in rows]


async def delete_usage(usage_id: int) -> None:
    """Forget one usage (the place that held the snapshot is gone)."""
    async with async_session() as session:
        await session.execute(delete(TemplateUsage).where(TemplateUsage.id == usage_id))
        await session.commit()


async def delete_usages_of_reference(module: str, reference: str) -> None:
    """Forget every usage a place of a module made (it no longer holds any snapshot)."""
    async with async_session() as session:
        await session.execute(
            delete(TemplateUsage).where(TemplateUsage.module == module, TemplateUsage.reference == reference)
        )
        await session.commit()


async def delete_usages_of_template(kind: str, template_id: int) -> int:
    """Forget the usages of a template that is deleted; returns how many there were."""
    async with async_session() as session:
        result: Any = await session.execute(
            delete(TemplateUsage).where(TemplateUsage.kind == kind, TemplateUsage.template_id == template_id)
        )
        await session.commit()
        return int(result.rowcount or 0)
