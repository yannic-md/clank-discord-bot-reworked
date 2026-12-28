import re
from dataclasses import replace
from enum import StrEnum

from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.sanitize import shorten
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import SERVER_DESCRIPTION_MAX_LENGTH, SHOWN_DESCRIPTION_MAX_LENGTH
from features.global_chat.designs.shared import plain_title
from features.global_chat.safety.link_safety import links_in

# what is no plain text: a mention of anybody or anything, an emoji of one server, a time, a slash command
_SPECIAL: re.Pattern[str] = re.compile(
    r"<(?:@[!&]?|#)\d+>|<a?:\w+:\d+>|<t:-?\d+(?::\w)?>|</[^<>]+:\d+>|@(?:everyone|here)", re.IGNORECASE
)


class DescriptionProblem(StrEnum):
    """Why a description cannot be used."""

    TOO_LONG = "too_long"
    SPECIAL = "special"
    """It has a mention, an emoji of a server or a time in it."""
    LINK = "link"
    BLOCKED = "blocked"
    """A check of the texts of the chat turned it down (see `MessageActions.text_checks`)."""


def normalise_description(text: str) -> str:
    """`text` as it is stored: one line without a space too many."""
    return " ".join(text.split())


def description_problem(text: str) -> DescriptionProblem | None:
    """Why `text` (normalised) cannot be a description, `None` if it can."""
    if len(text) > SERVER_DESCRIPTION_MAX_LENGTH:
        return DescriptionProblem.TOO_LONG
    if _SPECIAL.search(text):
        return DescriptionProblem.SPECIAL
    if links_in(text):
        return DescriptionProblem.LINK
    return None


def invite_visible(config: GuildConfig, stats: ServerStats | None) -> bool:
    """Whether the other servers get the invite of a server: what its admins chose - while they did not, only a community
    server shows it."""
    if config.invite_public is not None:
        return config.invite_public
    return stats is not None and stats.community


def shown_invite(config: GuildConfig | None, stats: ServerStats | None) -> str | None:
    """The invite of a server as the others may see it, `None` if they may not (or there is none)."""
    if config is None or not invite_visible(config, stats):
        return None
    return config.stored_invite_url


def shown_description(config: GuildConfig | None, stats: ServerStats | None) -> str | None:
    """What stands below the name of a server: what it says about itself - and while its admins never touched that, what
    Discord says about it. Given as one line that formats, pings and links nothing; `None` if nothing is shown."""
    written: str | None = config.description if config is not None else None
    # `None`: never touched. An empty text is a choice too (the description was deleted): then nothing is shown
    text: str | None = written if written is not None else (stats.description if stats is not None else None)
    if not text or links_in(text):  # (Discord's description of a community server can have an address in it)
        return None
    return plain_title(shorten(normalise_description(text), SHOWN_DESCRIPTION_MAX_LENGTH)) or None


def shown_server(config: GuildConfig | None, stats: ServerStats | None) -> ServerStats | None:
    """The statistics of a server as the messages of the chat show them: with the description of `shown_description`."""
    if stats is None:
        return None
    return replace(stats, description=shown_description(config, stats))
