import asyncio
import logging
import math
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from logging import Logger

from discord import Message

from core.db.repositories.global_chat.experience_repository import (
    GuildDayDelta,
    UserDayDelta,
    UserDelta,
    add_experience,
    list_user_stats,
)
from core.db.repositories.global_chat.message_repository import MessageRecord
from features.global_chat.config import (
    XP_COOLDOWN_SECONDS,
    XP_FLUSH_INTERVAL_SECONDS,
    XP_MIN_CHARS,
    XP_PER_MESSAGE_MAX,
    XP_PER_MESSAGE_MIN,
)
from features.global_chat.levels.curve import level_for
from features.global_chat.safety.cooldown import KeyedCooldown
from features.global_chat.safety.duplicates import Fingerprint, fingerprint

logger: Logger = logging.getLogger("discord")

_MARKUP = re.compile(r"<(?:a?:\w+:\d+|@[!&]?\d+|#\d+|t:-?\d+(?::\w)?|/[^:<>]+:\d+)>")
"""What Discord writes as `<...>`: custom emojis, mentions, times and command links - nothing the author wrote out."""


def is_worth_experience(message: Message) -> bool:
    """Whether a message says enough to be rewarded: a file, a sticker, or `XP_MIN_CHARS` letters and digits (emojis,
    mentions and signs do not count)."""
    if message.attachments or message.stickers:
        return True
    text: str = _MARKUP.sub("", message.content)
    return sum(1 for character in text if character.isalnum()) >= XP_MIN_CHARS


@dataclass(slots=True)
class UserStats:
    """The experience and the messages of a user."""

    xp: int = 0
    messages: int = 0


class ExperienceService:
    """The experience, the levels and the message counts of the users.

    All of it is in memory, so the message path never waits for a database; what changed is written behind, every
    `XP_FLUSH_INTERVAL_SECONDS`. What a message is worth is decided when it is passed on (`award`) and stored with it;
    the author gets it once its way is over and it reached a server (`expect`, then `settle`). Only what was given can be
    taken back (`revoke`).
    """

    def __init__(
        self, *, clock: Callable[[], float] = time.monotonic, roll: Callable[[int, int], int] = random.randint
    ) -> None:
        """Start with nobody having any experience (see `load`). `clock` is the time in seconds for the cooldown and
        `roll` picks the amount of a message."""
        self._stats: dict[int, UserStats] = {}
        self._cooldown: KeyedCooldown = KeyedCooldown(XP_COOLDOWN_SECONDS, clock)
        self._previous: dict[int, Fingerprint] = {}
        """The last message of every user: the same one again is worth nothing."""
        self._on_the_way: dict[int, tuple[int | None, int]] = {}
        """The messages that are being passed on, with their author and what they are worth: none of it was given yet."""
        self._taken_down: set[int] = set()
        """Those of them the team deleted meanwhile: they give no experience."""
        self._roll: Callable[[int, int], int] = roll
        self.multipliers: list[Callable[[int], float]] = []
        """Each is asked how many times the usual experience a user (by ID) gets - for events and perks."""
        self.level_up_listeners: list[Callable[[int, int], None]] = []
        """Each is told the user and their new level when somebody reaches one."""
        self._users: dict[int, UserDelta] = {}
        self._user_days: dict[tuple[int, date], UserDayDelta] = {}
        self._guild_days: dict[tuple[int, date], GuildDayDelta] = {}
        self._task: asyncio.Task[None] | None = None
        self._flush_lock: asyncio.Lock = asyncio.Lock()

    #
    #                                       LIFECYCLE
    #

    async def load(self) -> None:
        """Remember what the database knows."""
        self._stats = {record.user_id: UserStats(record.xp, record.messages) for record in await list_user_stats()}

    def start(self) -> None:
        """Start writing what changed to the database, every `XP_FLUSH_INTERVAL_SECONDS`."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Stop the writer and write what is left."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.flush()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(XP_FLUSH_INTERVAL_SECONDS)
            await self.flush()

    #
    #                                       READING
    #

    def stats_of(self, user_id: int) -> UserStats | None:
        """The experience and the messages of a user, `None` if none of their messages was ever passed on."""
        stats: UserStats | None = self._stats.get(user_id)
        return None if stats is None else replace(stats)

    def level_of(self, user_id: int) -> int:
        """The level of a user."""
        stats: UserStats | None = self._stats.get(user_id)
        return level_for(stats.xp if stats is not None else 0)

    def writers(self) -> list[int]:
        """The users who have written in the chat."""
        return [user_id for user_id, stats in self._stats.items() if stats.messages]

    def level_with(self, user_id: int, message_id: int, xp: int) -> tuple[int, bool]:
        """The level the author of a message has once it counts, and whether this message takes them there. `xp` is what
        it is worth; what their earlier messages still on the way are worth counts as had already, so that a level is
        announced once."""
        stats: UserStats | None = self._stats.get(user_id)
        before: int = (stats.xp if stats is not None else 0) + sum(
            worth
            for other, (author_id, worth) in self._on_the_way.items()
            if author_id == user_id and other < message_id and other not in self._taken_down
        )
        level: int = level_for(before + xp)
        return level, level > level_for(before)

    def position_of(self, user_id: int) -> int | None:
        """The place of a user among all who wrote, by experience (users with the same share a place), or `None`."""
        stats: UserStats | None = self._stats.get(user_id)
        if stats is None:
            return None
        return 1 + sum(1 for other in self._stats.values() if other.xp > stats.xp)

    #
    #                                       EARNING
    #

    def award(self, message: Message) -> int:
        """What a message that is being passed on is worth (0: nothing), decided now: it has to say enough, must not be
        the previous message of its author again and needs `XP_COOLDOWN_SECONDS` since the last rewarded one."""
        user_id: int = message.author.id
        current: Fingerprint | None = fingerprint(message)
        repeated: bool = current is not None and self._previous.get(user_id) == current
        if current is not None:
            self._previous[user_id] = current
        if repeated or not is_worth_experience(message) or self._cooldown.remaining(user_id) > 0:
            return 0

        self._cooldown.start(user_id)
        factor: float = math.prod(multiplier(user_id) for multiplier in self.multipliers)
        return round(self._roll(XP_PER_MESSAGE_MIN, XP_PER_MESSAGE_MAX) * factor)

    def expect(self, record: MessageRecord) -> None:
        """A message is on its way to the servers; `settle` says how that ended."""
        self._on_the_way[record.id] = record.author_id, record.xp

    def settle(self, record: MessageRecord, *, reached: bool) -> None:
        """The way of a message is over. It counts if at least one server got it (`reached`) - without experience if the
        team deleted it meanwhile."""
        taken_down: bool = record.id in self._taken_down
        self._on_the_way.pop(record.id, None)
        self._taken_down.discard(record.id)
        if reached:
            self.credit(replace(record, xp=0) if taken_down else record)

    def credit(self, record: MessageRecord) -> None:
        """A message reached the servers: it counts, and its author gets what it is worth."""
        author_id: int | None = record.author_id
        if author_id is None:
            return

        day: date = record.created_at.date()
        self._change(author_id, day, xp=record.xp, messages=1, rewarded_at=record.created_at if record.xp else None)
        guild_id: int | None = record.origin_guild_id
        if guild_id is not None:
            self._add_guild_day(GuildDayDelta(guild_id, day, 1))

    def revoke(self, record: MessageRecord, reached: bool) -> None:
        """A message was taken down by the team: its author loses what they got for it (the message still counts) - and
        nothing else. One that is still on its way gives nothing when it arrives, and one that no server got (`reached`)
        never gave anything."""
        if record.id in self._on_the_way:
            self._taken_down.add(record.id)
        elif reached and record.author_id is not None and record.xp:
            self._change(record.author_id, record.created_at.date(), xp=-record.xp, messages=0)

    def _change(self, user_id: int, day: date, *, xp: int, messages: int, rewarded_at: datetime | None = None) -> None:
        stats: UserStats = self._stats.setdefault(user_id, UserStats())
        before: int = level_for(stats.xp)
        stats.xp += xp
        stats.messages += messages
        self._add_user(UserDelta(user_id, xp, messages, rewarded_at))
        self._add_user_day(UserDayDelta(user_id, day, xp, messages))

        level: int = level_for(stats.xp)
        if level <= before:
            return
        for listener in self.level_up_listeners:
            # noinspection PyBroadException
            try:
                listener(user_id, level)
            except Exception:
                logger.exception("A Global-Chat level-up hook failed")

    #
    #                                       WRITING
    #

    def _add_user(self, delta: UserDelta) -> None:
        waiting: UserDelta | None = self._users.get(delta.user_id)
        if waiting is not None:
            times: list[datetime] = [time_ for time_ in (waiting.last_xp_at, delta.last_xp_at) if time_ is not None]
            delta = UserDelta(
                delta.user_id, waiting.xp + delta.xp, waiting.messages + delta.messages, max(times, default=None)
            )
        self._users[delta.user_id] = delta

    def _add_user_day(self, delta: UserDayDelta) -> None:
        key: tuple[int, date] = (delta.user_id, delta.day)
        waiting: UserDayDelta | None = self._user_days.get(key)
        if waiting is not None:
            delta = UserDayDelta(delta.user_id, delta.day, waiting.xp + delta.xp, waiting.messages + delta.messages)
        self._user_days[key] = delta

    def _add_guild_day(self, delta: GuildDayDelta) -> None:
        key: tuple[int, date] = (delta.guild_id, delta.day)
        waiting: GuildDayDelta | None = self._guild_days.get(key)
        if waiting is not None:
            delta = GuildDayDelta(delta.guild_id, delta.day, waiting.messages + delta.messages)
        self._guild_days[key] = delta

    async def flush(self) -> None:
        """Write what changed. What could not be written stays for the next try."""
        async with self._flush_lock:
            if not (self._users or self._user_days or self._guild_days):
                return
            users, self._users = self._users, {}
            user_days, self._user_days = self._user_days, {}
            guild_days, self._guild_days = self._guild_days, {}

            written: bool = False
            # noinspection PyBroadException
            try:
                await add_experience(list(users.values()), list(user_days.values()), list(guild_days.values()))
                written = True
            except Exception:
                logger.exception("Global-Chat could not write the experience of %d users, trying again", len(users))
            finally:  # (also when the writer is stopped in the middle of it)
                if not written:
                    for user in users.values():
                        self._add_user(user)
                    for user_day in user_days.values():
                        self._add_user_day(user_day)
                    for guild_day in guild_days.values():
                        self._add_guild_day(guild_day)
