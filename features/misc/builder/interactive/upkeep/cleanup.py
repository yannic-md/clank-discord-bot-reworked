import asyncio
import calendar
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import groupby
from logging import Logger
from zoneinfo import ZoneInfo

from discord import Client, Forbidden, HTTPException, NotFound
from discord.abc import Messageable

from core.db.repositories.interactive_builder.interactive_item_repository import (
    delete_items_for_channel,
    delete_items_for_guild,
    delete_items_for_messages,
    delete_unattached_items,
    list_stored_guild_ids,
    list_stored_messages,
)
from features.misc.builder.interactive.upkeep.presence import Presence, look_up_channel

logger: Logger = logging.getLogger("discord")

CLEANUP_TIME: time = time(3, 0, tzinfo=ZoneInfo("Europe/Berlin"))
"""When the cleanup runs, on its day: in the middle of the night."""
CLEANUP_WEEKDAY: int = calendar.SUNDAY
"""The day of the week it runs on. Once a week is enough: what piles up in between is only some rows."""
UNATTACHED_AFTER: timedelta = timedelta(days=1)
"""How old an item that never got a message has to be to count as left behind - a message is sent within minutes."""
PAUSE_BETWEEN_REQUESTS: float = 0.25
"""Seconds between two requests to Discord: the cleanup is no hurry, and the bot has other things to ask Discord for."""


def is_cleanup_day(now: datetime) -> bool:
    """Whether the cleanup runs on the day `now` falls on."""
    return now.weekday() == CLEANUP_WEEKDAY


@dataclass(slots=True)
class SweepResult:
    """What a cleanup did."""

    guilds: int = 0
    """Servers the bot is not in any more: all their items were dropped."""
    channels: int = 0
    """Channels that are gone or that the bot cannot read any more: all their items were dropped."""
    messages: int = 0
    """Single messages that are gone: their items were dropped."""
    unattached: int = 0
    """Items that never got a message and were left behind."""
    unchecked: int = 0
    """Messages that could not be checked and were kept."""


async def _find_channel(client: Client, channel_id: int) -> tuple[Presence, Messageable | None]:
    """The channel (or thread) with this id: from the cache of the bot, otherwise as Discord has it."""
    return await look_up_channel(client.get_channel, client.fetch_channel, channel_id)


async def _find_message(channel: Messageable, message_id: int) -> Presence:
    """Whether the message is still there. Not being allowed to read it counts for the whole channel: whoever may not
    read a message may not read any other of it."""
    try:
        await channel.fetch_message(message_id)
    except NotFound:
        return Presence.GONE
    except Forbidden:
        return Presence.NO_ACCESS
    except HTTPException:
        return Presence.UNKNOWN
    return Presence.HERE


async def _drop_left_guilds(client: Client) -> int:
    """Drop the items of the servers the bot is not in any more; returns how many servers that were."""
    present = {guild.id for guild in client.guilds}
    if not present:  # a bot without a single server is more likely a cache that is not filled than the truth
        return 0

    left = [guild_id for guild_id in await list_stored_guild_ids() if guild_id not in present]
    for guild_id in left:
        await delete_items_for_guild(guild_id)
    return len(left)


async def _drop_missing_in_channel(client: Client, channel_id: int, message_ids: list[int], result: SweepResult) -> None:
    """Drop the items of the messages of one channel that are gone - or of the whole channel, if that is gone or the bot
    cannot read it any more."""
    presence, channel = await _find_channel(client, channel_id)
    if presence in (Presence.GONE, Presence.NO_ACCESS):
        await delete_items_for_channel(channel_id)
        result.channels += 1
        return
    if channel is None:
        result.unchecked += len(message_ids)
        return

    gone: list[int] = []
    for message_id in message_ids:
        presence = await _find_message(channel, message_id)
        await asyncio.sleep(PAUSE_BETWEEN_REQUESTS)
        if presence is Presence.NO_ACCESS:
            await delete_items_for_channel(channel_id)  # whoever may not read one message may not read the others either
            result.channels += 1
            return
        if presence is Presence.GONE:
            gone.append(message_id)
        elif presence is Presence.UNKNOWN:
            result.unchecked += 1

    if gone:
        await delete_items_for_messages(gone)
        result.messages += len(gone)


async def _drop_missing_messages(client: Client, result: SweepResult) -> None:
    """Ask Discord for every message that has stored items, one channel after the other, and drop what is gone. Servers
    that are down at the moment are skipped: their messages cannot be judged."""
    unavailable = {guild.id for guild in client.guilds if guild.unavailable}
    stored = [message for message in await list_stored_messages() if message.guild_id not in unavailable]

    for channel_id, entries in groupby(stored, key=lambda message: message.channel_id):
        if client.is_closed():
            return
        await _drop_missing_in_channel(client, channel_id, [entry.message_id for entry in entries], result)


async def sweep(client: Client) -> SweepResult:
    """Go through everything that is stored and drop what nobody can use any more: the items of servers the bot left,
    of channels and messages that are gone or that the bot cannot read any more, and those that never got a message."""
    await client.wait_until_ready()
    result = SweepResult()
    result.guilds = await _drop_left_guilds(client)
    await _drop_missing_messages(client, result)
    result.unattached = await delete_unattached_items(UNATTACHED_AFTER)
    return result


async def sweep_and_report(client: Client) -> None:
    """`sweep`, and say in the log what it did."""
    result = await sweep(client)
    logger.info(
        "Interactive builder cleanup: %d servers left, %d channels gone or unreadable, %d messages gone, "
        "%d items without a message, %d messages not checked.",
        result.guilds,
        result.channels,
        result.messages,
        result.unattached,
        result.unchecked,
    )
