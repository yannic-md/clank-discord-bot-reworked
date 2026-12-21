from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.mysql.dml import Insert as MySQLInsert

from core.db.base import async_session
from core.db.models.language.guild_language import GuildLanguage
from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage


async def get_guild_language(guild_id: int) -> SupportedLanguage:
    """Fetch the language configured for a guild.

    Args:
        guild_id (int): Snowflake ID of the guild.

    Returns:
        SupportedLanguage: The guild's configured language, or `DEFAULT_LANGUAGE`
            if no settings row exists yet for the guild.
    """
    async with async_session() as session:
        settings: GuildLanguage | None = await session.get(GuildLanguage, guild_id)
        return settings.language if settings else DEFAULT_LANGUAGE


async def set_guild_language(guild_id: int, language: SupportedLanguage) -> None:
    """Create or update the language configured for a guild.

    Args:
        guild_id (int): Snowflake ID of the guild.
        language (SupportedLanguage): The language to store for the guild.
    """
    async with async_session() as session:
        stmt: MySQLInsert = mysql_insert(GuildLanguage).values(guild_id=guild_id, language=language)
        stmt = stmt.on_duplicate_key_update(language=stmt.inserted.language)
        await session.execute(stmt)
        await session.commit()


async def list_guild_languages(guild_ids: Collection[int]) -> dict[int, SupportedLanguage]:
    """Fetch the languages of many guilds at once.

    Args:
        guild_ids (Collection[int]): Snowflake IDs of the guilds.

    Returns:
        dict[int, SupportedLanguage]: The configured language of every guild that has a settings row; a guild
            without one is not part of the result (it uses `DEFAULT_LANGUAGE`).
    """
    if not guild_ids:
        return {}

    async with async_session() as session:
        rows = await session.execute(
            select(GuildLanguage.guild_id, GuildLanguage.language).where(GuildLanguage.guild_id.in_(guild_ids))
        )
        return {row.guild_id: row.language for row in rows}
