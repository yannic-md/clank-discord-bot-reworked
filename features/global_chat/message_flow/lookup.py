import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from discord.utils import snowflake_time

from core.db.repositories.global_chat.message_repository import MessageRecord, get_message_by_copy
from features.global_chat.common.ids import utc_now
from features.global_chat.config import RETENTION_DAYS

_JUMP_LINK = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(?P<guild>\d+)/(?P<channel>\d+)/(?P<message>\d+)"
)


class LookupStatus(StrEnum):
    """What the search for the Global-Chat message behind a copy came to."""

    FOUND = "found"
    TOO_OLD = "too_old"
    """The copy is older than `RETENTION_DAYS`: its message is not tracked any longer, only Discord's own tools work."""
    UNKNOWN = "unknown"
    """The copy is no part of the Global-Chat (or its message was never stored)."""


@dataclass(frozen=True, slots=True)
class CopyLookup:
    """The result of `resolve_copy`: the message if there is one, and why not otherwise."""

    status: LookupStatus
    message: MessageRecord | None = None


@dataclass(frozen=True, slots=True)
class JumpLink:
    """The parts of a link to a message."""

    guild_id: int
    channel_id: int
    message_id: int


def parse_jump_link(text: str) -> JumpLink | None:
    """The message a jump link (`https://discord.com/channels/<server>/<channel>/<message>`) points to, if `text` is one."""
    match = _JUMP_LINK.fullmatch(text.strip())
    if match is None:
        return None
    return JumpLink(int(match["guild"]), int(match["channel"]), int(match["message"]))


async def resolve_copy(guild_id: int, webhook_message_id: int, *, now: datetime | None = None) -> CopyLookup:
    """The Global-Chat message that the copy with this Discord message ID on `guild_id` belongs to.

    A copy that is older than the retention is answered `TOO_OLD` without asking the database.
    """
    current: datetime = now or utc_now()
    oldest_kept: datetime = current.replace(tzinfo=UTC) - timedelta(days=RETENTION_DAYS)
    if snowflake_time(webhook_message_id) < oldest_kept:
        return CopyLookup(LookupStatus.TOO_OLD)

    message: MessageRecord | None = await get_message_by_copy(guild_id, webhook_message_id)
    if message is None:
        return CopyLookup(LookupStatus.UNKNOWN)
    return CopyLookup(LookupStatus.FOUND, message)


async def resolve_jump_link(link: str, *, now: datetime | None = None) -> CopyLookup:
    """`resolve_copy` for a jump link; a text that is no jump link is `UNKNOWN`."""
    parsed: JumpLink | None = parse_jump_link(link)
    if parsed is None:
        return CopyLookup(LookupStatus.UNKNOWN)
    return await resolve_copy(parsed.guild_id, parsed.message_id, now=now)
