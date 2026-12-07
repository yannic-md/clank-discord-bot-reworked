from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.embed_builder.embed_template import EmbedTemplate


@dataclass(frozen=True, slots=True)
class EmbedTemplateRecord:
    """A stored embed template with its payload, decoupled from the ORM model and from discord.py.

    `embeds_data` is the raw JSON payload (a list of `discord.Embed.to_dict()`
    dicts); converting it to/from `discord.Embed` is the feature layer's job.
    """

    id: int
    user_id: int
    guild_id: int
    name: str
    icon: str
    content: str
    embeds_data: list[dict[str, object]]
    rows_data: list[list[dict[str, object]]]
    """The message's button rows, each a list of inline button definitions (empty if there are none)."""


def _to_record(row: EmbedTemplate) -> EmbedTemplateRecord:
    """Convert a database row into a record; a malformed `embeds` column counts as empty."""
    # `embeds` is a JSON column: a hand-edited or corrupted row could hold something
    # other than the expected array of embed dicts. Anything that is not a list is
    # treated as "no embeds" rather than propagated as a type error downstream.
    stored: object = row.embeds
    stored_rows: object = row.components
    rows = [list(entry) for entry in stored_rows if isinstance(entry, list)] if isinstance(stored_rows, list) else []
    return EmbedTemplateRecord(
        id=row.id,
        user_id=row.user_id,
        guild_id=row.guild_id,
        name=row.name,
        icon=row.icon,
        content=row.message_content,
        embeds_data=list(stored) if isinstance(stored, list) else [],
        rows_data=rows,
    )


async def get_template(template_id: int) -> EmbedTemplateRecord | None:
    """The template with this id - with its payload - or `None` if there is none (any more).

    The caller has to check that the template belongs to whoever asks: the id alone says nothing about that.
    """
    async with async_session() as session:
        row = await session.get(EmbedTemplate, template_id)
        return _to_record(row) if row is not None else None


async def upsert_template(
    user_id: int,
    guild_id: int,
    name: str,
    icon: str,
    content: str,
    embeds_data: list[dict[str, object]],
    rows_data: list[list[dict[str, object]]],
    folder_id: int | None,
) -> int:
    """Create the template, or replace the owner's existing one with the same name; returns its id.

    The owner is the user (`guild_id` 0) or the server (`user_id` 0). On replace, `created_at` is left as it was - only
    the payload, the folder and `updated_at` change.
    """
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(EmbedTemplate).values(
            user_id=user_id,
            guild_id=guild_id,
            name=name,
            icon=icon,
            message_content=content,
            embeds=embeds_data,
            components=rows_data,
            folder_id=folder_id,
        )

        stmt = stmt.on_duplicate_key_update(
            icon=stmt.inserted.icon,
            message_content=stmt.inserted.message_content,
            embeds=stmt.inserted.embeds,
            components=stmt.inserted.components,
            folder_id=stmt.inserted.folder_id,
            updated_at=func.now(),
        )

        await session.execute(stmt)
        await session.commit()
        template_id = await session.scalar(
            select(EmbedTemplate.id).where(
                EmbedTemplate.user_id == user_id, EmbedTemplate.guild_id == guild_id, EmbedTemplate.name == name
            )
        )
        assert template_id is not None, "the template that was just stored is there"
        return template_id
