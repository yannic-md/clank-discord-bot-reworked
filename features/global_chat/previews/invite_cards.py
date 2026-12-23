import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from logging import Logger

from discord import Client, HTTPException, Invite, Message, NotFound
from discord.utils import snowflake_time

from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    INVITE_CACHE_SECONDS,
    INVITE_LOOKUP_COOLDOWN_SECONDS,
    INVITE_MAX_CARDS,
    INVITE_NEGATIVE_CACHE_SECONDS,
    LINK_CACHE_SIZE,
)
from features.global_chat.message_flow.model import InviteCard
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.safety.cooldown import KeyedCooldown

logger: Logger = logging.getLogger("discord")

_INVITE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/([A-Za-z0-9-]{2,32})", re.IGNORECASE
)


class InviteCards:
    """Build step that turns the Discord invites of a message into a card of the server behind them: its name, picture,
    description, how many members and how many are online - and a button to join.

    Looked up with `Client.fetch_invite`, which is a request to Discord, so it is kept small: an invite is looked up once
    in a while (the result - also "does not work" - is remembered), a user can make the bot look up new invites only
    every few seconds, and a message gets at most `INVITE_MAX_CARDS` cards. A server that the Global-Chat does not want to
    promote (banned) can be left out with `filters`.
    """

    def __init__(self, client: Client, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Create it with the client that talks to Discord."""
        self._client: Client = client
        self._clock: Callable[[], float] = clock
        self._cache: OrderedDict[str, tuple[float, InviteCard | None]] = OrderedDict()
        self._lookups: KeyedCooldown = KeyedCooldown(INVITE_LOOKUP_COOLDOWN_SECONDS, clock)
        self.filters: list[Callable[[int], bool]] = []
        """Each is asked with the ID of the server behind an invite and returns `False` to leave its card out."""

    @staticmethod
    def codes_in(text: str) -> list[str]:
        """The invite codes in a text, in order, without duplicates."""
        found: list[str] = []
        for code in _INVITE.findall(text):
            if code not in found:
                found.append(code)
        return found[:INVITE_MAX_CARDS]

    async def step(self, message: Message, _config: GuildConfig, draft: Draft) -> None:
        """Add a card for every invite of the message to the draft."""
        draft.cards.extend(await self.cards_for(message.content, message.author.id))

    async def cards_for(self, text: str, user_id: int) -> tuple[InviteCard, ...]:
        """The cards for the invites in a text."""
        cards: list[InviteCard] = []
        for code in self.codes_in(text):
            card: InviteCard | None = await self._card(code, user_id)
            if card is not None:
                cards.append(card)
        return tuple(cards)

    def _remembered(self, code: str) -> tuple[bool, InviteCard | None]:
        """What is known about an invite: whether the cache has an answer, and the answer."""
        cached: tuple[float, InviteCard | None] | None = self._cache.get(code)
        if cached is None or cached[0] <= self._clock():
            return False, None

        self._cache.move_to_end(code)
        return True, cached[1]

    def _remember(self, code: str, card: InviteCard | None) -> None:
        lifetime: float = INVITE_CACHE_SECONDS if card is not None else INVITE_NEGATIVE_CACHE_SECONDS
        self._cache[code] = (self._clock() + lifetime, card)
        self._cache.move_to_end(code)
        while len(self._cache) > LINK_CACHE_SIZE:
            self._cache.popitem(last=False)

    async def _card(self, code: str, user_id: int) -> InviteCard | None:
        """The card of an invite - from the cache, or looked up (if the user may make the bot look something up)."""
        known, card = self._remembered(code)
        if known:
            return card

        if self._lookups.remaining(user_id) > 0:
            return None
        self._lookups.start(user_id)

        try:
            invite: Invite = await self._client.fetch_invite(code, with_counts=True)
        except NotFound:
            self._remember(code, None)
            return None
        except HTTPException:
            logger.info("Could not look up the invite %s", code)
            return None

        card = self._build(invite)
        self._remember(code, card)
        return card

    def _build(self, invite: Invite) -> InviteCard | None:
        """The card for an invite, or `None` if its server is to be left out."""
        guild = invite.guild
        if guild is None:
            return None

        guild_id: int | None = getattr(guild, "id", None)
        if guild_id is not None and not all(allowed(guild_id) for allowed in self.filters):
            return None

        icon = getattr(guild, "icon", None)
        return InviteCard(
            url=f"https://discord.gg/{invite.code}",
            name=getattr(guild, "name", None) or invite.code,
            members=invite.approximate_member_count,
            online=invite.approximate_presence_count,
            icon_url=icon.replace(size=128, static_format="png").url if icon is not None else None,
            created=int(snowflake_time(guild_id).timestamp()) if guild_id is not None else None,
        )
