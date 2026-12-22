import logging
from logging import Logger
from typing import Protocol

from discord import AllowedMentions, Client, Forbidden, HTTPException, Member, User
from discord.abc import Messageable

from core.db.repositories.global_chat.guild_repository import set_guild_status
from core.enums.global_chat import GuildStatus
from core.i18n.translator import lookup, translate
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.delivery.engine import DeliveryQueue

logger: Logger = logging.getLogger("discord")


class HealthTarget(Protocol):
    """The part of the Global-Chat runtime that `mark_broken` works on."""

    client: Client
    registry: GuildRegistry
    queue: DeliveryQueue


def reason_text(config: GuildConfig, reason: str) -> str:
    """The reason a server stopped working, in the language of the server (an unknown one is shown as it is)."""
    key: str = f"global_chat.setup.health.reason.{reason}"
    return lookup(config.language, key) or translate(config.language, "global_chat.setup.health.reason.other", reason=reason)


async def notify_admins(client: Client, config: GuildConfig, reason: str) -> bool:
    """Tell the admins that the Global-Chat of their server stopped and how to fix it: in the chat channel if the bot can
    still write there, otherwise to the owner of the server. Returns whether somebody was told."""
    text: str = translate(config.language, "global_chat.setup.health.broken", reason=reason_text(config, reason))

    channel = client.get_channel(config.channel_id)
    if isinstance(channel, Messageable):
        try:
            await channel.send(text, allowed_mentions=AllowedMentions.none())
        except Forbidden, HTTPException:
            pass
        else:
            return True

    guild = client.get_guild(config.guild_id)
    if guild is None:
        return False

    owner: Member | User | None = guild.owner
    owner_id: int | None = guild.owner_id
    if owner is None and owner_id is None:
        return False

    try:
        if owner is not None:
            await owner.send(text, allowed_mentions=AllowedMentions.none())
        else:
            assert owner_id is not None
            await (await client.fetch_user(owner_id)).send(text, allowed_mentions=AllowedMentions.none())
    except Forbidden, HTTPException:
        logger.info("Could not tell the owner of server %s that its Global-Chat stopped", config.guild_id)
        return False
    return True


async def mark_broken(runtime: HealthTarget, guild_id: int, reason: str) -> bool:
    """Stop the Global-Chat of a server whose channel or webhook is gone, and tell its admins.

    Nothing is sent to the server any more (an invalid request counts against Discord's limit for the bot), until its
    admins run the setup again. Returns `False` if the server is not connected or was broken already.
    """
    config: GuildConfig | None = runtime.registry.get(guild_id)
    if config is None or config.status is GuildStatus.BROKEN:
        return False

    runtime.registry.set_status(guild_id, GuildStatus.BROKEN)
    runtime.queue.forget(guild_id)
    # noinspection PyBroadException
    try:
        await set_guild_status(guild_id, GuildStatus.BROKEN, reason)
    except Exception:
        logger.exception("Global-Chat could not store that server %s is broken", guild_id)

    logger.warning("Global-Chat of server %s stopped: %s", guild_id, reason)
    await notify_admins(runtime.client, config, reason)
    return True
