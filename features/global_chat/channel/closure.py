import logging
import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from logging import Logger

from discord import (
    AllowedMentions,
    Client,
    Colour,
    Forbidden,
    HTTPException,
    Member,
    Message,
    NotFound,
    SeparatorSpacing,
    User,
)
from discord.ui import Container, LayoutView, Separator, TextDisplay

from core.db.repositories.global_chat.guild_repository import set_guild_closed_message
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.channels import messageable_channel, partial_message
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.config import CLOSURE_MAX_DAYS, CLOSURE_MIN_SECONDS, LOCK_ACCENT_COLOUR, UNLOCK_ACCENT_COLOUR
from features.misc.builder.embed.validation import convert_to_datetime

logger: Logger = logging.getLogger("discord")

_PART = re.compile(r"(\d+(?:[.,]\d+)?)\s*([a-zäöüß]+)")
"""One part of a duration: a number and its unit (`2h`, `30 Minuten`, `1,5 days`)."""

_UNITS: dict[str, timedelta] = {
    **dict.fromkeys(("m", "min", "mins", "minute", "minuten", "minutes"), timedelta(minutes=1)),
    **dict.fromkeys(("h", "std", "stunde", "stunden", "hr", "hrs", "hour", "hours"), timedelta(hours=1)),
    **dict.fromkeys(("d", "t", "tag", "tage", "tagen", "day", "days"), timedelta(days=1)),
    **dict.fromkeys(("w", "woche", "wochen", "week", "weeks"), timedelta(weeks=1)),
}


class ClosureProblem(StrEnum):
    """Why what an admin typed cannot be used - `global_chat.setup.closure.<value>` says it."""

    UNREADABLE_DURATION = "invalid_duration"
    UNREADABLE_TIME = "invalid_time"
    TOO_SOON = "too_soon"
    TOO_FAR = "too_far"


class ClosureError(ValueError):
    """What an admin typed for the duration or the time cannot be used."""

    def __init__(self, problem: ClosureProblem) -> None:
        """Remember what is wrong."""
        super().__init__(problem.value)
        self.problem: ClosureProblem = problem


def parse_duration(text: str) -> timedelta:
    """How long a text says: `30m`, `2h`, `1d`, `1d 12h`, `2 Stunden`, `1,5 days` - minutes, hours, days and weeks, in German
    or English, one or more parts.

    Raises:
        ClosureError: It is no duration (a number without a unit, an unknown unit, anything else).
    """
    lowered: str = text.strip().lower()
    total: timedelta = timedelta()
    for number, unit in _PART.findall(lowered):
        if unit not in _UNITS:
            raise ClosureError(ClosureProblem.UNREADABLE_DURATION)
        total += _UNITS[unit] * float(number.replace(",", "."))

    rest: str = re.sub(r"\b(?:und|and)\b", " ", _PART.sub(" ", lowered)).strip(" ,+")
    if total <= timedelta() or rest:
        raise ClosureError(ClosureProblem.UNREADABLE_DURATION)
    return total


def _naive_utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(tzinfo=None)


def _checked(moment: datetime, now: datetime) -> datetime:
    """`moment` if it is a little ahead and not too far, else what is wrong with it."""
    if moment < now + timedelta(seconds=CLOSURE_MIN_SECONDS):
        raise ClosureError(ClosureProblem.TOO_SOON)
    if moment > now + timedelta(days=CLOSURE_MAX_DAYS):
        raise ClosureError(ClosureProblem.TOO_FAR)
    return moment


def closing_until(duration: str, now: datetime) -> datetime:
    """When a chat that is closed for `duration` opens again (naive UTC, like the database stores it).

    Raises:
        ClosureError: The duration cannot be read, is shorter than a minute or longer than `CLOSURE_MAX_DAYS`.
    """
    return _checked(now + parse_duration(duration), now)


def opening_at(text: str, now: datetime) -> datetime:
    """The moment a text says (naive UTC): a duration from now (`2h`) or a time (`in 2h`, `18:00`, `morgen 18:00`,
    `20.12.2026 18:00` - German time).

    Raises:
        ClosureError: The text cannot be read, is not at least a minute ahead or is further away than `CLOSURE_MAX_DAYS`.
    """
    try:
        moment: datetime = now + parse_duration(text)
    except ClosureError:
        try:
            moment = _naive_utc(convert_to_datetime(text))
        except ValueError:
            raise ClosureError(ClosureProblem.UNREADABLE_TIME) from None
    return _checked(moment, now)


def when_text(moment: datetime) -> str:
    """A moment (naive UTC) as Discord shows it in the time zone of whoever reads it: the date and how far away it is."""
    epoch: int = int(moment.replace(tzinfo=UTC).timestamp())
    return f"<t:{epoch}:F> (<t:{epoch}:R>)"


def relative_text(moment: datetime) -> str:
    """A moment (naive UTC) as Discord shows how far away it is, in the language of whoever reads it: "in 5 minutes"."""
    return f"<t:{int(moment.replace(tzinfo=UTC).timestamp())}:R>"


def closure_text(language: SupportedLanguage, key: str, *, until: datetime | None = None, reason: str | None = None) -> str:
    """A text of the setup (`key` is `global_chat.setup.<...>`), with `{when}` filled in if the chat opens again by itself
    and the reason built into the sentence (where the text has its `{reason}`) if there is one."""
    reason_part: str = (
        translate(language, "global_chat.setup.closure.with_reason", reason=code_span(reason)) if reason else ""
    )
    return translate(language, key, when=when_text(until) if until is not None else "", reason=reason_part)


def code_span(text: str) -> str:
    """Text for a code span: a backtick would end the span, so it is turned into an apostrophe."""
    return text.replace("`", "'")


def lock_view(
    language: SupportedLanguage, actor: Member | User, *, reason: str | None, until: datetime | None
) -> LayoutView:
    """The message that tells a channel its Global-Chat was locked: by whom, why (always a line: "no reason given" if nobody
    said) and when it opens again (`until`; if there is no time, when a team member has sorted it out)."""
    lines: list[str] = [
        translate(language, "global_chat.lock.locked.text", user=actor.mention, id=actor.id),
        "",
        _reason_line(language, "locked", reason),
    ]
    if until is not None:
        lines.append(translate(language, "global_chat.lock.locked.opens", when=relative_text(until)))
    else:
        lines.append(translate(language, "global_chat.lock.locked.opens_permanent"))
    return _view(language, "locked", LOCK_ACCENT_COLOUR, lines)


def unlock_view(language: SupportedLanguage, actor: Member | User | None, *, reason: str | None) -> LayoutView:
    """The message that tells a channel its Global-Chat is open again: by itself (no `actor`) or lifted by a team member -
    with a line for the reason (always: "no reason given" if the one who lifted it said none)."""
    lines: list[str] = [
        translate(language, "global_chat.lock.unlocked.text"),
        "",
        _reason_line(language, "unlocked", reason),
    ]
    if actor is None:
        lines.append(translate(language, "global_chat.lock.unlocked.automatic"))
    else:
        lines.append(translate(language, "global_chat.lock.unlocked.by", user=actor.mention, id=actor.id))
    return _view(language, "unlocked", UNLOCK_ACCENT_COLOUR, lines)


def _reason_line(language: SupportedLanguage, kind: str, reason: str | None) -> str:
    """The line with the reason of a message (`kind` is `locked` or `unlocked`) - or with the words that there is none."""
    shown: str = code_span(reason) if reason else translate(language, "global_chat.lock.no_reason")
    return translate(language, f"global_chat.lock.{kind}.reason", reason=shown)


def _view(language: SupportedLanguage, kind: str, colour: int, lines: list[str]) -> LayoutView:
    container: Container = Container(accent_colour=Colour(colour))
    container.add_item(TextDisplay(translate(language, f"global_chat.lock.{kind}.title")))
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    container.add_item(TextDisplay("\n".join(lines)))

    view: LayoutView = LayoutView(timeout=None)
    view.add_item(container)
    return view


async def post_view(client: Client, config: GuildConfig, view: LayoutView) -> Message | None:
    """Tell everybody in the chat channel of a server something (that the chat was locked or opened). Nobody is pinged by
    it - it may hold what an admin typed. Returns the message; `None` if it could not be posted (the bot may not be able
    to write there)."""
    channel = messageable_channel(client, config.channel_id)
    if channel is None:
        return None

    try:
        return await channel.send(view=view, allowed_mentions=AllowedMentions.none())
    except Forbidden, HTTPException:
        logger.info("Could not post a notice in the Global-Chat channel of server %s", config.guild_id)
        return None


async def unpin_lock_message(client: Client, config: GuildConfig) -> None:
    """Unpin the message that says the chat is closed (the chat opens). It may be gone already, or the bot may not be
    allowed to - then it stays where it is."""
    closed_message_id: int | None = config.closed_message_id
    if closed_message_id is None:
        return

    message = partial_message(client, config.channel_id, closed_message_id)
    if message is None:
        return

    try:
        await message.unpin(reason="Global-Chat opened")
    except NotFound, Forbidden, HTTPException:
        logger.info("Could not unpin the lock message in the Global-Chat channel of server %s", config.guild_id)


async def _edit_lock_message(client: Client, config: GuildConfig, view: LayoutView) -> bool:
    """Show a new lock message in the one that is pinned already. Returns whether that worked - the message may be gone, or
    the bot may not be allowed to change it."""
    closed_message_id: int | None = config.closed_message_id
    if closed_message_id is None:
        return False

    message = partial_message(client, config.channel_id, closed_message_id)
    if message is None:
        return False

    try:
        await message.edit(view=view, allowed_mentions=AllowedMentions.none())
    except NotFound, Forbidden, HTTPException:
        logger.info("Could not edit the lock message in the Global-Chat channel of server %s", config.guild_id)
        return False
    return True


def overwrites_lock(config: GuildConfig, *, opened: bool, until: datetime | None, reason: str | None) -> bool:
    """Whether what an admin asks for would replace a lock that exists: the chat is closed already and the admin gives a new
    time or reason (closing) or a time to open at (opening). Closing or opening without anything new changes nothing."""
    if config.status is not GuildStatus.CLOSED:
        return False
    return until is not None if opened else (until is not None or reason is not None)


async def announce_lock(
    client: Client, registry: GuildRegistry, config: GuildConfig, actor: Member | User, reason: str | None
) -> None:
    """Show that the chat is locked (`config` is the chat as it is closed now): the pinned lock message of an earlier closing
    is changed to say what is true now. If there is none, or it cannot be changed, a new message is posted and pinned
    until the chat opens - the old one is unpinned, so only the current one stays up - and remembered, to be unpinned
    later."""
    view: LayoutView = lock_view(config.language, actor, reason=reason, until=config.closed_until)
    if await _edit_lock_message(client, config, view):
        return

    message: Message | None = await post_view(client, config, view)
    if message is None:
        return

    await unpin_lock_message(client, config)
    try:
        await message.pin(reason="Global-Chat locked")
    except Forbidden, HTTPException:
        logger.info("Could not pin the lock message in the Global-Chat channel of server %s", config.guild_id)
        await set_guild_closed_message(config.guild_id, None)
        registry.set_closed_message(config.guild_id, None)
        return

    await set_guild_closed_message(config.guild_id, message.id)
    registry.set_closed_message(config.guild_id, message.id)


async def announce_unlock(client: Client, config: GuildConfig, actor: Member | User | None, reason: str | None) -> None:
    """Post the message that says the chat is open again - by itself (no `actor`) or lifted by a team member."""
    await post_view(client, config, unlock_view(config.language, actor, reason=reason))
