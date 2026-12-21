import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from discord import Message

from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.sanitize import message_text
from features.global_chat.config import COMMAND_MIN_LETTERS, COMMAND_PREFIX_SYMBOLS, MESSAGE_MAX_LENGTH
from features.global_chat.safety.cooldown import MessageCooldowns


@dataclass(frozen=True, slots=True)
class Verdict:
    """Why a message is not passed on. The user gets the hint `global_chat.hint.<hint_key>` (if there is one and they were
    not told lately), and the original message is deleted unless `keep_message` is set."""

    hint_key: str | None = None
    variables: Mapping[str, object] = field(default_factory=dict)
    keep_message: bool = False
    """Hold the message instead of rejecting it (it stays in the channel, see the verification of a new user)."""


Guard = Callable[[Message, GuildConfig], Awaitable[Verdict | None]]
"""A check a message has to pass before it is passed on: `None` lets it pass, a `Verdict` stops it. Bans, the lock of the
chat, the verification, the word filter and the link protection are guards; they are asked in the order of their priority."""

PRIORITY_FOREIGN: int = 10
PRIORITY_LENGTH: int = 100
PRIORITY_DUPLICATE: int = 150
PRIORITY_COOLDOWN: int = 200
PRIORITY_VERIFICATION: int = 300
PRIORITY_CONTENT: int = 400
"""The order of the guards of the Global-Chat itself. A message that is not for the chat at all (the command of another bot)
is looked at first, so nothing is done to it. What must stop a message next - the ban of a user or a server, the lock of
the whole chat - belongs below `PRIORITY_LENGTH`. A message that is too long and one that was sent before come before the
cooldown (they are not sent, so they must not start one), the filters that need the text above `PRIORITY_VERIFICATION`."""

_COMMAND = re.compile("[" + re.escape(COMMAND_PREFIX_SYMBOLS) + "][^\\W\\d_]{" + str(COMMAND_MIN_LETTERS) + ",}")


def is_prefix_command(text: str) -> bool:
    """Whether a text starts like the command of a bot with a prefix: a symbol like `.` or `!` and, right behind it, letters
    (`.help`, `!ping`, `-play song`). A symbol alone or several of them (`???`, `...`, `?!`), one with a space behind it,
    a number (`$5`, `+1`) and a face (`;D`, `-_-`) are no commands."""
    return _COMMAND.match(text) is not None


async def prefix_command_guard(message: Message, _config: GuildConfig) -> Verdict | None:
    """Leaves the command of a bot with a prefix alone - many servers still have such bots, and the command is meant for
    them: it is not passed on, and it is not deleted, answered, counted for the cooldown or held for the rules."""
    if is_prefix_command(message.content):
        return Verdict(keep_message=True)
    return None


async def length_guard(message: Message, _config: GuildConfig) -> Verdict | None:
    """Stops a message that is too long for a chat that every server reads (`MESSAGE_MAX_LENGTH` characters, counted the way
    it would be shown: mentions resolved). It stays in the channel, so the user can copy it, shorten it and send it again."""
    length: int = len(message_text(message))
    if length <= MESSAGE_MAX_LENGTH:
        return None
    return Verdict("too_long", {"length": length, "limit": MESSAGE_MAX_LENGTH}, keep_message=True)


class CooldownGuard:
    """Lets a message of a user pass only if neither the user nor the server wrote too lately (see `MessageCooldowns`)."""

    def __init__(self, cooldowns: MessageCooldowns, *, user_factor: Callable[[int], float] | None = None) -> None:
        """`user_factor` tells how much a rank shortens the cooldown of a user (1.0 = not at all)."""
        self._cooldowns: MessageCooldowns = cooldowns
        self._user_factor: Callable[[int], float] | None = user_factor
        self.exempt: set[int] = set()
        """Users without a cooldown (members of the Global-Team)."""

    async def __call__(self, message: Message, config: GuildConfig) -> Verdict | None:
        """The verdict for a message: `None`, or the cooldown hint with the seconds the user has to wait."""
        user_factor = self._user_factor
        factor: float = user_factor(message.author.id) if user_factor is not None else 1.0
        wait: float = self._cooldowns.acquire(
            message.author.id, config.guild_id, user_factor=factor, exempt=message.author.id in self.exempt
        )
        if wait <= 0:
            return None
        return Verdict("cooldown", {"seconds": max(1, round(wait))})


async def content_guard(message: Message, _config: GuildConfig) -> Verdict | None:
    """Stops what a webhook cannot send: polls, and messages that carry nothing (no text, no attachment, no sticker)."""
    if message.poll is not None:
        return Verdict("poll")
    if not (message.content.strip() or message.attachments or message.stickers):
        return Verdict("empty")
    return None
