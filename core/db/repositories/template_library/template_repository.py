from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from core.db.base import async_session
from core.db.models.container_builder.container_template import ContainerTemplate
from core.db.models.embed_builder.embed_template import EmbedTemplate
from core.db.repositories.template_library.owners import KIND_CONTAINER, KIND_EMBED, NO_GUILD

_MODELS: dict[str, type[EmbedTemplate] | type[ContainerTemplate]] = {
    KIND_EMBED: EmbedTemplate,
    KIND_CONTAINER: ContainerTemplate,
}


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    """What the library knows about a template without its payload - enough to list, filter and search it.

    A user has plenty of templates and every one holds a whole message, so the screens never load them all: they work
    with these, and load the payload of the one template that is chosen.
    """

    kind: str
    id: int
    user_id: int
    guild_id: int
    name: str
    icon: str
    folder_id: int | None
    created_at: datetime | None
    updated_at: datetime | None


def to_info(kind: str, row: Any) -> TemplateInfo:
    """The info of a row (or of a result row of the columns the info needs) of the table of `kind`."""
    return TemplateInfo(
        kind=kind,
        id=row.id,
        user_id=row.user_id,
        guild_id=row.guild_id,
        name=row.name,
        icon=row.icon,
        folder_id=row.folder_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def list_infos(user_id: int, guild_id: int) -> list[TemplateInfo]:
    """The templates `user_id` may use in the server `guild_id`: their own and those of the server, both kinds, without
    payload and ordered by name. With no server (`guild_id` 0) these are the personal ones only."""
    infos: list[TemplateInfo] = []
    async with async_session() as session:
        for kind, model in _MODELS.items():
            owned = and_(model.user_id == user_id, model.guild_id == NO_GUILD)
            rows = await session.execute(
                select(
                    model.id,
                    model.user_id,
                    model.guild_id,
                    model.name,
                    model.icon,
                    model.folder_id,
                    model.created_at,
                    model.updated_at,
                )
                .where(or_(owned, model.guild_id == guild_id) if guild_id != NO_GUILD else owned)
                .order_by(model.name)
            )
            infos.extend(to_info(kind, row) for row in rows)
    return infos


async def get_info(kind: str, template_id: int) -> TemplateInfo | None:
    """The info of one template, or `None` if there is none (any more)."""
    model = _MODELS.get(kind)
    if model is None:
        return None

    async with async_session() as session:
        row = await session.get(model, template_id)
        return to_info(kind, row) if row is not None else None


async def count_owned(user_id: int, guild_id: int) -> int:
    """How many templates (of both kinds) the owner has: a user's personal ones (`guild_id` 0), or those of a server
    (`user_id` 0)."""
    total = 0
    async with async_session() as session:
        for model in _MODELS.values():
            total += (
                await session.scalar(
                    select(func.count()).select_from(model).where(model.user_id == user_id, model.guild_id == guild_id)
                )
                or 0
            )
    return total


async def rename_template(kind: str, template_id: int, name: str) -> bool:
    """Give the template another name. `False` if it is gone, or if the owner has a template of that name already."""
    return await _update(kind, template_id, name=name)


async def set_folder(kind: str, template_id: int, folder_id: int | None) -> bool:
    """Move the template into a folder (`None`: out of every folder). `False` if it is gone."""
    return await _update(kind, template_id, folder_id=folder_id)


async def delete_template(kind: str, template_id: int) -> bool:
    """Delete the template. `False` if it was gone already."""
    model = _MODELS.get(kind)
    if model is None:
        return False

    async with async_session() as session:
        result: Any = await session.execute(delete(model).where(model.id == template_id))
        await session.commit()
        return bool(result.rowcount)


async def _update(kind: str, template_id: int, **values: object) -> bool:
    """Change columns of a template; `False` if there is no such template or the change would break a unique key."""
    model = _MODELS.get(kind)
    if model is None:
        return False

    async with async_session() as session:
        try:
            result: Any = await session.execute(update(model).where(model.id == template_id).values(**values))
            await session.commit()
        except IntegrityError:
            return False
        return bool(result.rowcount)
