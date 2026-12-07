from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.template_library.template_user_state import TemplateUserState


@dataclass(frozen=True, slots=True)
class UserStateRecord:
    """What a user keeps for one template: whether it is a favourite, and when they last used it."""

    kind: str
    template_id: int
    favourite: bool
    last_used_at: datetime | None


async def list_states(user_id: int) -> list[UserStateRecord]:
    """What the user keeps for their templates - favourites and the ones used lately."""
    async with async_session() as session:
        rows = await session.scalars(select(TemplateUserState).where(TemplateUserState.user_id == user_id))
        return [UserStateRecord(row.kind, row.template_id, bool(row.favourite), row.last_used_at) for row in rows]


async def set_favourite(user_id: int, kind: str, template_id: int, favourite: bool) -> None:
    """Make the template a favourite of the user - or take it out of their favourites again."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(TemplateUserState).values(
            user_id=user_id, kind=kind, template_id=template_id, favourite=favourite
        )
        await session.execute(stmt.on_duplicate_key_update(favourite=stmt.inserted.favourite))
        await session.commit()


async def touch_used(user_id: int, kind: str, template_id: int) -> None:
    """Remember that the user used the template just now."""
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(TemplateUserState).values(
            user_id=user_id, kind=kind, template_id=template_id, last_used_at=func.now()
        )
        await session.execute(stmt.on_duplicate_key_update(last_used_at=func.now()))
        await session.commit()


async def delete_states_of_template(kind: str, template_id: int) -> None:
    """Forget what every user kept for a template that is deleted."""
    async with async_session() as session:
        await session.execute(
            delete(TemplateUserState).where(TemplateUserState.kind == kind, TemplateUserState.template_id == template_id)
        )
        await session.commit()
