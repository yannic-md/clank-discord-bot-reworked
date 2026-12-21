import re
import time
from collections.abc import Callable

from discord import Message

from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    COOLDOWN_PRUNE_EVERY,
    DUPLICATE_MIN_DIGITS,
    DUPLICATE_MIN_DIGITS_STUCK,
    DUPLICATE_MIN_LETTERS,
    DUPLICATE_MIN_WORDS,
    DUPLICATE_OTHER_USER_WINDOW_SECONDS,
    DUPLICATE_WINDOW_SECONDS,
)
from features.global_chat.safety.guards import Verdict

Fingerprint = tuple[str, tuple[tuple[str, int], ...], tuple[int, ...]]
"""What makes a message the same as another: its text, its files (name and size) and its stickers."""

_RANDOM_NUMBER = re.compile(rf"\W*\d{{{DUPLICATE_MIN_DIGITS},}}\W*")
"""A word that is only a long number, with or without signs around it: `4821`, `#4821`, `[4821]`, `4821!`."""

_STUCK_NUMBER = re.compile(rf"(?<=[^\W\d_])\d{{{DUPLICATE_MIN_DIGITS_STUCK},}}$")
"""A long number right behind the letters of the last word: `spam48291`."""


def _text_key(text: str) -> str:
    """What of a text is compared: the text without the long numbers at its start and its end - a bot that puts a random
    number there gets no new message that way. Only if enough is left (`DUPLICATE_MIN_WORDS` words with
    `DUPLICATE_MIN_LETTERS` letters) - else the whole text is compared, so "Level 150" and "Level 160" or "gg 123" and
    "gg 456" are different messages. Numbers inside the sentence and short numbers always count."""
    words: list[str] = text.split()
    start, end = 0, len(words)
    while start < end and _RANDOM_NUMBER.fullmatch(words[start]):
        start += 1
    while end > start and _RANDOM_NUMBER.fullmatch(words[end - 1]):
        end -= 1

    kept: list[str] = words[start:end]
    if kept:
        kept[-1] = _STUCK_NUMBER.sub("", kept[-1])
    letters: int = sum(1 for word in kept for character in word if character.isalpha())
    if len(kept) >= DUPLICATE_MIN_WORDS and letters >= DUPLICATE_MIN_LETTERS:
        return " ".join(kept)
    return text


def fingerprint(message: Message) -> Fingerprint | None:
    """The fingerprint of a message, or `None` if there is nothing to compare (no text, no file, no sticker). The text is
    compared as it was written - the white space between the words does not count, and neither do long numbers at its
    start or end (see `_text_key`) - so a bot cannot get past with an extra space or a random number. The files and the
    stickers have to be the same."""
    text: str = " ".join(message.content.split())
    files: tuple[tuple[str, int], ...] = tuple(sorted((file.filename, file.size) for file in message.attachments))
    stickers: tuple[int, ...] = tuple(sorted(sticker.id for sticker in message.stickers))
    if not (text or files or stickers):
        return None
    return _text_key(text), files, stickers


class DuplicateGuard:
    """Turns down a message that is the one before it (a random number at its start or end does not make it another one) -
    spam bots and raids repeat themselves.

    Two things count as "the one before": the message of the same user right before (for `DUPLICATE_WINDOW_SECONDS`) and
    the message that was passed on right before in the whole chat, of anybody (for the shorter
    `DUPLICATE_OTHER_USER_WINDOW_SECONDS`) - so many accounts that paste the same text one after the other are stopped
    after the first. A, B, A is fine, and "gm" may be said every day. Only a message that was really passed on is
    remembered (see `remember`): one that was turned down or held for another reason does not stop anybody from sending it.
    The user is the same on every server.

    In memory only - the message path never waits for a database. Users whose time ran out are forgotten from time to time.
    """

    def __init__(
        self,
        window_seconds: float = DUPLICATE_WINDOW_SECONDS,
        other_user_window_seconds: float = DUPLICATE_OTHER_USER_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the guard; the windows are how long a message counts as the one before (of the same user, of anybody),
        `clock` is the time in seconds."""
        self.window_seconds: float = window_seconds
        self.other_user_window_seconds: float = other_user_window_seconds
        self._clock: Callable[[], float] = clock
        self._last: dict[int, tuple[Fingerprint, float]] = {}
        self._latest: tuple[Fingerprint, float] | None = None
        self._remembered: int = 0

    async def __call__(self, message: Message, _config: GuildConfig) -> Verdict | None:
        """The verdict for a message: `None`, or the hint that it is a duplicate (of the user's own message, or of the
        message of somebody else that came right before)."""
        current: Fingerprint | None = fingerprint(message)
        if current is None:
            return None

        now: float = self._clock()
        own: tuple[Fingerprint, float] | None = self._last.get(message.author.id)
        if own is not None and own[0] == current and now - own[1] < self.window_seconds:
            return Verdict("duplicate")

        latest: tuple[Fingerprint, float] | None = self._latest
        if latest is not None and latest[0] == current and now - latest[1] < self.other_user_window_seconds:
            return Verdict("duplicate_other")
        return None

    def remember(self, message: Message) -> None:
        """A message is passed on: it is the one the next message of its author - and the next message of anybody - is
        compared with."""
        current: Fingerprint | None = fingerprint(message)
        if current is None:
            return

        now: float = self._clock()
        self._last[message.author.id] = (current, now)
        self._latest = (current, now)
        self._remembered += 1
        if self._remembered >= COOLDOWN_PRUNE_EVERY:
            self.prune()

    def prune(self) -> None:
        """Forget every user whose message is too old to count."""
        self._remembered = 0
        now: float = self._clock()
        self._last = {user: entry for user, entry in self._last.items() if now - entry[1] < self.window_seconds}

    def __len__(self) -> int:
        """How many users are remembered."""
        return len(self._last)
