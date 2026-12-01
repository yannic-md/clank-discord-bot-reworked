from collections.abc import Awaitable, Callable
from enum import Enum, auto

from discord import Forbidden, HTTPException, NotFound
from discord.abc import Messageable


class Presence(Enum):
    """What is known about a channel or message."""

    HERE = auto()
    """It exists and the bot can read it."""
    GONE = auto()
    """Discord does not know it any more."""
    NO_ACCESS = auto()
    """The bot is not allowed to see it any more."""
    UNKNOWN = auto()
    """It could not be found out - Discord or the network has trouble, or the channel cannot hold messages."""


def as_messageable(channel: object) -> tuple[Presence, Messageable | None]:
    """`channel` as a place for messages - a channel that cannot hold any has nothing to judge its items by."""
    if isinstance(channel, Messageable):
        return Presence.HERE, channel
    return Presence.UNKNOWN, None


async def look_up_channel(
    cached: Callable[[int], object | None], fetch: Callable[[int], Awaitable[object]], channel_id: int
) -> tuple[Presence, Messageable | None]:
    """The channel (or thread) with this id: from the cache of the bot (`cached`), otherwise as Discord has it (`fetch`)
    - a thread that was archived is no longer cached."""
    known = cached(channel_id)
    if known is not None:
        return as_messageable(known)

    try:
        fetched = await fetch(channel_id)
    except NotFound:
        return Presence.GONE, None
    except Forbidden:
        return Presence.NO_ACCESS, None
    except HTTPException:
        return Presence.UNKNOWN, None
    return as_messageable(fetched)
