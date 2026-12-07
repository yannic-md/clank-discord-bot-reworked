from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.container_builder.container_template import ContainerTemplate


@dataclass(frozen=True, slots=True)
class ContainerTemplateRecord:
    """A stored container template with its payload, decoupled from the ORM model and from discord.py.

    `components_data` is the raw JSON payload (a list of plain component dicts);
    converting it to/from the builder's data model is the feature layer's job.
    """

    id: int
    user_id: int
    guild_id: int
    name: str
    icon: str
    components_data: list[dict[str, object]]


def _to_record(row: ContainerTemplate) -> ContainerTemplateRecord:
    """Convert a database row into a record; a malformed `components` column counts as empty."""
    # `components` is a JSON column: a hand-edited or corrupted row could hold something
    # other than the expected array. Anything that is not a list is treated as "no
    # components" rather than propagated as a type error downstream.
    stored: object = row.components
    return ContainerTemplateRecord(
        id=row.id,
        user_id=row.user_id,
        guild_id=row.guild_id,
        name=row.name,
        icon=row.icon,
        components_data=list(stored) if isinstance(stored, list) else [],
    )


async def get_template(template_id: int) -> ContainerTemplateRecord | None:
    """The template with this id - with its payload - or `None` if there is none (any more).

    The caller has to check that the template belongs to whoever asks: the id alone says nothing about that.
    """
    async with async_session() as session:
        row = await session.get(ContainerTemplate, template_id)
        return _to_record(row) if row is not None else None


async def upsert_template(
    user_id: int,
    guild_id: int,
    name: str,
    icon: str,
    components_data: list[dict[str, object]],
    folder_id: int | None,
) -> int:
    """Create the template, or replace the owner's existing one with the same name; returns its id.

    The owner is the user (`guild_id` 0) or the server (`user_id` 0). On replace, `created_at` is left as it was - only
    the payload, the folder and `updated_at` change.
    """
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(ContainerTemplate).values(
            user_id=user_id,
            guild_id=guild_id,
            name=name,
            icon=icon,
            components=components_data,
            folder_id=folder_id,
        )

        stmt = stmt.on_duplicate_key_update(
            icon=stmt.inserted.icon,
            components=stmt.inserted.components,
            folder_id=stmt.inserted.folder_id,
            updated_at=func.now(),
        )

        await session.execute(stmt)
        await session.commit()
        template_id = await session.scalar(
            select(ContainerTemplate.id).where(
                ContainerTemplate.user_id == user_id,
                ContainerTemplate.guild_id == guild_id,
                ContainerTemplate.name == name,
            )
        )
        assert template_id is not None, "the template that was just stored is there"
        return template_id
