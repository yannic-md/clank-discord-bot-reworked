import asyncio
import logging
import random
from collections.abc import Iterable
from dataclasses import dataclass, replace
from logging import Logger

from discord import Client, DiscordException, Guild, Member, Status

from features.global_chat.config import DESCRIPTION_LOAD_PAUSE_SECONDS, STATS_REFRESH_SPREAD_SECONDS

logger: Logger = logging.getLogger("discord")


@dataclass(frozen=True, slots=True)
class ServerStats:
    """What the Global-Chat shows about a server. `bot_count` is `None` while the members are not known: it is left out."""

    guild_id: int
    name: str
    icon_url: str | None
    member_count: int
    bot_count: int | None
    description: str | None
    online_count: int | None = None
    """How many members are online (bots included, as Discord counts them), `None` while the members are not known."""
    community: bool = False
    """Whether it is a community server (those show their invite unless they choose not to)."""


class StatsService:
    """The statistics of the connected servers, counted once and kept in memory - never counted for a message.

    The member count comes from the guild itself; the bot count needs the member list (the *Server Members* intent), so
    it is counted every few minutes and corrected whenever somebody joins or leaves. If the members are not known (yet),
    the bot count is left out instead of failing.
    """

    def __init__(self, client: Client) -> None:
        """Start without any statistics (see `refresh`)."""
        self._client: Client = client
        self._stats: dict[int, ServerStats] = {}
        self._descriptions: dict[int, str | None] = {}  # what Discord answered (see `load_description`)

    def get(self, guild_id: int) -> ServerStats | None:
        """The statistics of a server, as counted last; `None` if it has not been counted yet."""
        return self._stats.get(guild_id)

    def tracks(self, guild_id: int) -> bool:
        """Whether the statistics of this server are kept."""
        return guild_id in self._stats

    def forget(self, guild_id: int) -> None:
        """Stop keeping the statistics of a server (it left the Global-Chat)."""
        self._stats.pop(guild_id, None)
        self._descriptions.pop(guild_id, None)

    def refresh(self, guild: Guild) -> ServerStats:
        """Count a server again (name, icon, members and bots) and keep the result."""
        previous: ServerStats | None = self._stats.get(guild.id)
        bot_count: int | None = (
            sum(1 for member in guild.members if member.bot)
            if guild.chunked
            else (previous.bot_count if previous is not None else None)
        )

        online_count: int | None = (
            sum(1 for member in guild.members if member.status is not Status.offline)
            if guild.chunked
            else (previous.online_count if previous is not None else None)
        )

        icon = guild.icon
        community: bool = "COMMUNITY" in guild.features
        stats = ServerStats(
            guild_id=guild.id,
            name=guild.name,
            icon_url=icon.url if icon is not None else None,
            member_count=guild.member_count or len(guild.members),
            bot_count=bot_count,
            description=self._descriptions.get(guild.id, guild.description) if community else guild.description,
            online_count=online_count,
            community=community,
        )
        self._stats[guild.id] = stats
        return stats

    async def load_description(self, guild_id: int) -> None:
        """Ask Discord what a community server says about itself, and keep it with its statistics.

        The cached guild cannot be relied on for this: the gateway may send no description with it although the server has
        one. So it is asked for on its own - when the bot starts, when a server is set up or changes and when its profile is
        looked at, never for a message. Only a community server can have one. Nothing changes if Discord does not answer.
        """
        guild: Guild | None = self._client.get_guild(guild_id)
        if guild is None or "COMMUNITY" not in guild.features:
            return
        try:
            asked: Guild = await self._client.fetch_guild(guild_id, with_counts=False)
        except DiscordException, OSError:
            logger.info("Could not ask Discord for the description of server %s", guild_id)
            return
        self._descriptions[guild_id] = asked.description
        if self.tracks(guild_id):  # (not if it left the Global-Chat meanwhile)
            self.refresh(guild)

    async def load_descriptions(
        self, guild_ids: Iterable[int], *, pause_seconds: float = DESCRIPTION_LOAD_PAUSE_SECONDS
    ) -> None:
        """`load_description` for one server after the other, with a pause between two so it is never a burst."""
        for guild_id in list(guild_ids):
            await self.load_description(guild_id)
            await asyncio.sleep(pause_seconds)

    async def refresh_many(
        self,
        guild_ids: Iterable[int],
        *,
        spread_seconds: float = STATS_REFRESH_SPREAD_SECONDS,
        jitter: random.Random | None = None,
    ) -> None:
        """Count the servers one after the other, spread over `spread_seconds` (with jitter) so no round is a burst.

        A server the bot cannot see is skipped and keeps its old numbers. With a spread of 0 the round only yields to
        the event loop between two servers.
        """
        ids: list[int] = list(guild_ids)
        if not ids:
            return

        generator: random.Random = jitter or random.Random()
        pause: float = spread_seconds / len(ids)
        for guild_id in ids:
            guild: Guild | None = self._client.get_guild(guild_id)
            if guild is not None:
                self.refresh(guild)
            await asyncio.sleep(pause * (0.5 + generator.random()))

    def member_joined(self, member: Member) -> None:
        """Somebody joined a tracked server: its member count (and bot count) changed."""
        self._member_changed(member, +1)

    def member_left(self, member: Member) -> None:
        """Somebody left a tracked server."""
        self._member_changed(member, -1)

    def _member_changed(self, member: Member, step: int) -> None:
        stats: ServerStats | None = self._stats.get(member.guild.id)
        if stats is None:
            return

        bot_count: int | None = stats.bot_count
        if member.bot and bot_count is not None:
            bot_count = max(0, bot_count + step)

        member_count: int = member.guild.member_count or max(0, stats.member_count + step)
        self._stats[member.guild.id] = replace(stats, member_count=member_count, bot_count=bot_count)
