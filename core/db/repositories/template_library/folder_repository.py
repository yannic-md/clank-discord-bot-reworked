from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from core.db.base import async_session
from core.db.models.template_library.template_folder import TemplateFolder


@dataclass(frozen=True, slots=True)
class FolderRecord:
    """A stored folder of the template library."""

    id: int
    user_id: int
    guild_id: int
    name: str
    emoji: str


def _to_record(row: TemplateFolder) -> FolderRecord:
    """Convert a database row into a record."""
    return FolderRecord(id=row.id, user_id=row.user_id, guild_id=row.guild_id, name=row.name, emoji=row.emoji)


async def list_folders(user_id: int, guild_id: int) -> list[FolderRecord]:
    """The folders of one owner (a user: `guild_id` 0, or a server: `user_id` 0), ordered by name."""
    async with async_session() as session:
        rows = await session.scalars(
            select(TemplateFolder)
            .where(TemplateFolder.user_id == user_id, TemplateFolder.guild_id == guild_id)
            .order_by(TemplateFolder.name)
        )
        return [_to_record(row) for row in rows]


async def get_folder(folder_id: int) -> FolderRecord | None:
    """The folder with this id, or `None` if there is none (any more)."""
    async with async_session() as session:
        row = await session.get(TemplateFolder, folder_id)
        return _to_record(row) if row is not None else None


async def count_folders(user_id: int, guild_id: int) -> int:
    """How many folders the owner has."""
    async with async_session() as session:
        return (
            await session.scalar(
                select(func.count())
                .select_from(TemplateFolder)
                .where(TemplateFolder.user_id == user_id, TemplateFolder.guild_id == guild_id)
            )
            or 0
        )


async def create_folder(user_id: int, guild_id: int, name: str, emoji: str) -> int | None:
    """Create a folder and return its id - or `None` if the owner has a folder of that name already."""
    async with async_session() as session:
        row = TemplateFolder(user_id=user_id, guild_id=guild_id, name=name, emoji=emoji)
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:
            return None
        return row.id


async def rename_folder(folder_id: int, name: str, emoji: str) -> bool:
    """Change the name and emoji of a folder. `False` if it is gone, or the owner has a folder of that name already."""
    async with async_session() as session:
        try:
            result: Any = await session.execute(
                update(TemplateFolder).where(TemplateFolder.id == folder_id).values(name=name, emoji=emoji)
            )
            await session.commit()
        except IntegrityError:
            return False
        return bool(result.rowcount)


async def delete_folder(folder_id: int) -> bool:
    """Delete a folder; the templates in it become unsorted (the database sets their folder to `NULL`). `False` if it
    was gone already."""
    async with async_session() as session:
        result: Any = await session.execute(delete(TemplateFolder).where(TemplateFolder.id == folder_id))
        await session.commit()
        return bool(result.rowcount)
