import asyncio
import logging
import random
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache
from logging import Logger

from discord import Client, Forbidden, HTTPException, TextChannel

from core.db.repositories.global_chat.guild_repository import set_guild_topic_template
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import lookup
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.stats import StatsService
from features.global_chat.config import MAX_TOPIC_LENGTH, TOPIC_UPDATE_SPREAD_SECONDS
from features.misc.builder.formatting import format_number

logger: Logger = logging.getLogger("discord")

_VARIABLE = re.compile(r"\{\{(user|server)}}|\{(user|server)}")
"""A counter in a description: `{user}` or `{server}`. Written twice (`{{user}}`) it stands for the text `{user}`, so a
description can explain the counters."""

_NUMBER: str = r"[0-9]+(?:[.,][0-9]+)*"
"""What a counter looks like once it was written (`1234`, `1.234` and `1,234` all do)."""

_TOKEN = re.compile(r"\{user}|\{server}|" + _NUMBER + r"|\w+|\s+|.", re.DOTALL)
"""The pieces a description is compared in: a variable, a number, a word, white space, any other character."""

_ANY_NUMBER: str = "\x00"
"""What every number is compared as - the counters of a description are not the numbers they were written as any more."""


@dataclass(frozen=True, slots=True)
class ChatNumbers:
    """What the counters of the description of the chat channel say about the Global-Chat as a whole."""

    servers: int
    """How many servers are connected (and open)."""
    users: int
    """How many people those servers have (without their bots, as far as these are known)."""


def default_template(language: SupportedLanguage) -> str:
    """The description the bot writes, with the counters still in it (`{user}` and `{server}`)."""
    text: str | None = lookup(language, "global_chat.topic.text")
    assert text is not None  # every language has it (the locale check makes sure)
    return text


def render(template: str, numbers: ChatNumbers, language: SupportedLanguage) -> str:
    """A description with the counters filled in: `{user}` and `{server}` become the numbers, written the way the
    language writes them; a counter written twice (`{{user}}`) stays the text `{user}`."""

    def fill(match: re.Match[str]) -> str:
        if match.group(1):
            return "{" + match.group(1) + "}"
        return format_number(language, numbers.users if match.group(2) == "user" else numbers.servers)

    return _VARIABLE.sub(fill, template)


def pattern(template: str) -> re.Pattern[str]:
    """What `render` makes of a template, whatever the numbers are: used to tell whether a description is still the one the
    bot wrote - or one the server changed since."""
    parts: list[str] = []
    end: int = 0
    for match in _VARIABLE.finditer(template):
        parts.append(re.escape(template[end : match.start()]))
        parts.append(re.escape("{" + match.group(1) + "}") if match.group(1) else _NUMBER)
        end = match.end()
    parts.append(re.escape(template[end:]))
    return re.compile("".join(parts), re.DOTALL)


def _earlier(text: str) -> re.Pattern[str]:
    """What an earlier description of the bot looked like: `{}` in `text` stands for a number, `{a|b}` for a choice."""
    parts: list[str] = []
    for index, part in enumerate(re.split(r"\{([^{}]*)}", text)):
        if index % 2 == 0:
            parts.append(re.escape(part))
        else:
            parts.append(
                "(?:" + "|".join(re.escape(choice) for choice in part.split("|")) + ")" if "|" in part else "[0-9]+"
            )
    return re.compile("".join(parts))


@cache
def _default_patterns() -> tuple[re.Pattern[str], ...]:
    """What the description of the bot is - in every language (a server may have changed its language) - and what it was
    before: a description of the bot of an earlier version is still the bot's and is written anew, not taken for the
    server's own."""
    current: tuple[re.Pattern[str], ...] = tuple(pattern(default_template(language)) for language in SupportedLanguage)
    earlier: tuple[re.Pattern[str], ...] = (
        # (German) before "User" stood behind the first counter
        pattern(default_template(SupportedLanguage.GERMAN).replace("**{user}** User in", "**{user}** in")),
        # the first design: servers, messages of today and in total, and the state of the chat
        _earlier(
            "🌍 Global-Chat · alles, was hier geschrieben wird, geht an {} verbundene Server · Heute: {} Nachrichten · "
            "Gesamt: {} Nachrichten · Status: {geöffnet|für diesen Server geschlossen|vom Team gesperrt} · "
            "Regeln: /global-chat regeln"
        ),
        _earlier(
            "🌍 Global-Chat · everything written here is sent to {} connected servers · Today: {} messages · "
            "Total: {} messages · Status: {open|closed for this server|locked by the team} · Rules: /global-chat rules"
        ),
    )
    return current + earlier


def is_default(description: str) -> bool:
    """Whether a description is the one the bot writes (in any language, and also the ones of earlier versions)."""
    return any(candidate.fullmatch(description) for candidate in _default_patterns())


def _compared(token: str) -> str:
    return _ANY_NUMBER if re.fullmatch(_NUMBER, token) else token


def adapt(template: str, description: str) -> str:
    """The template that a description makes which the server changed - one that keeps the counters where they still are.

    The server sees numbers where it has counters, not `{user}` and `{server}`, so a small change of the description (a word
    here, a new line there) must not cost it its counters. The description is compared with the text the old template
    makes: a number that stands where a counter stood - between the same words - is a counter again, and so is a `{user}`
    that was written as text (`{{user}}`) a text again. A number the server wrote itself, or one whose surroundings it
    changed, stays a number; a `{user}` or `{server}` it typed is a counter.
    """
    before: list[tuple[str, str | None]] = []  # what a token is compared as, and what it is in a template (if not plain)
    end: int = 0
    for match in _VARIABLE.finditer(template):
        before.extend((_compared(token), None) for token in _TOKEN.findall(template[end : match.start()]))
        if match.group(1):
            before.append(("{" + match.group(1) + "}", "{{" + match.group(1) + "}}"))
        else:
            before.append((_ANY_NUMBER, "{" + match.group(2) + "}"))
        end = match.end()
    before.extend((_compared(token), None) for token in _TOKEN.findall(template[end:]))

    after: list[str] = _TOKEN.findall(description)
    matcher = SequenceMatcher(None, [key for key, _ in before], [_compared(token) for token in after], autojunk=False)
    again: dict[int, str] = {}
    for block in matcher.get_matching_blocks():
        # a counter is only taken over if the words around it are the same (else any number of the server might be one)
        if any(token.isalpha() for token in after[block.b : block.b + block.size]):
            for offset in range(block.size):
                written: str | None = before[block.a + offset][1]
                if written is not None:
                    again[block.b + offset] = written
    return "".join(again.get(index, token) for index, token in enumerate(after))


def _clean(description: str | None) -> str:
    """A description as Discord gives it back: without the spaces and line breaks around it."""
    return (description or "").replace("\r\n", "\n").strip()


class TopicService:
    """Writes the description of every Global-Chat channel: it explains the chat and shows how many people and servers it
    reaches.

    A server can write its own description. What it writes is kept - and the counters of the description it changed stay
    counters, wherever they still are (see `adapt`): they are filled in again and again, in the text of the server. A
    description that is not the bot's is never replaced, until the server is set up again (see `refresh`).

    Discord lets a channel be edited only about twice in ten minutes, so the descriptions are written rarely (every
    `TOPIC_UPDATE_INTERVAL_SECONDS`), one server after the other, and only when the text changed. It never goes through the
    delivery queue. Only text channels have a description; for the others nothing is written.
    """

    def __init__(self, client: Client, registry: GuildRegistry, stats: StatsService) -> None:
        """Create it with the servers and the statistics the counters are made of."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._stats: StatsService = stats

    def numbers(self) -> ChatNumbers:
        """The numbers of the whole chat (counted once for all servers, from what is in memory)."""
        active: tuple[GuildConfig, ...] = self._registry.active()
        users: int = 0
        for config in active:
            stats = self._stats.get(config.guild_id)
            if stats is not None:
                users += max(0, stats.member_count - (stats.bot_count or 0))
        return ChatNumbers(len(active), users)

    async def refresh(self, config: GuildConfig, numbers: ChatNumbers | None = None, *, new_channel: bool = False) -> bool:
        """Write the description of one server's chat channel if it changed. Returns whether it was written.

        `new_channel` is for a chat that was just set up in this channel (or moved to it): a description the channel has
        already stays as it is - the bot only writes its own into a channel that has none.
        """
        channel = self._client.get_channel(config.channel_id)
        if not isinstance(channel, TextChannel) or config.status is GuildStatus.BROKEN:
            return False

        current: str = _clean(channel.topic)
        template: str = await self._template(config, current, new_channel=new_channel)
        text: str = render(template, numbers or self.numbers(), config.language)
        if text == current or len(text) > MAX_TOPIC_LENGTH:
            return False

        try:
            await channel.edit(topic=text, reason="Global-Chat statistics")
        except Forbidden, HTTPException:
            logger.info("Could not write the description of the Global-Chat channel of server %s", config.guild_id)
            return False
        return True

    async def _template(self, config: GuildConfig, current: str, *, new_channel: bool) -> str:
        """The description to write, with its counters still in it: the bot's - or the server's own, if it has one.

        What the channel says now tells which: if it is what the template of the server (or of the bot) makes, nothing
        changed. If it is something else, the server wrote it - and that is its description from now on.
        """
        if new_channel:
            if current and not is_default(current):  # (what the old channel had is forgotten, this one has its own)
                if config.topic_template != current:
                    await self._remember(config, current)
                return current

            if config.topic_template is not None:
                await self._remember(config, None)
            return default_template(config.language)

        own: str | None = config.topic_template
        template: str = default_template(config.language) if own is None else own
        if own is None:
            if is_default(current):
                return template
        elif pattern(template).fullmatch(current):
            return template

        changed: str = adapt(template, current)
        await self._remember(config, changed)
        return changed

    async def _remember(self, config: GuildConfig, template: str | None) -> None:
        """Keep the description of a server (`None`: the bot's again) - in the database, so it survives a restart."""
        await set_guild_topic_template(config.guild_id, template)
        self._registry.set_topic_template(config.guild_id, template)

    async def refresh_all(
        self, *, spread_seconds: float = TOPIC_UPDATE_SPREAD_SECONDS, jitter: random.Random | None = None
    ) -> int:
        """Write the descriptions of all servers, one after the other over `spread_seconds` (with jitter). Returns how many
        were written. A server whose description cannot be written does not stop the others."""
        configs: tuple[GuildConfig, ...] = self._registry.all()
        if not configs:
            return 0

        numbers: ChatNumbers = self.numbers()
        generator: random.Random = jitter or random.Random()
        pause: float = spread_seconds / len(configs)
        written: int = 0
        for config in configs:
            # noinspection PyBroadException
            try:
                written += int(await self.refresh(self._registry.get(config.guild_id) or config, numbers))
            except Exception:
                logger.exception("Could not refresh the Global-Chat description of server %s", config.guild_id)
            await asyncio.sleep(pause * (0.5 + generator.random()))
        return written
