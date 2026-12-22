import re
from collections.abc import Iterable

from discord import AllowedMentions, Message, Object

_USER_MENTION = re.compile(r"<@!?\d+>")
_ROLE_MENTION = re.compile(r"<@&\d+>")
_CHANNEL_MENTION = re.compile(r"<#\d+>")
# (Discord only pings the exact spelling, but nobody should have to rely on that)
_EVERYONE = re.compile(r"@(everyone|here)", re.IGNORECASE)

ZERO_WIDTH_SPACE: str = "​"


def ping_only(user_id: int) -> AllowedMentions:
    """What a message of the bot may ping: the one user it talks to (a hint, the question to accept the rules) and nobody
    else - no role, no `@everyone`, no `@here`, whatever the text says. A message that pings nobody uses
    `AllowedMentions.none()`."""
    return AllowedMentions(everyone=False, roles=False, users=[Object(id=user_id)], replied_user=False)


def neutralise_everyone(text: str) -> str:
    """`@everyone` and `@here` get a zero width space: they are no pings any more (and look the same)."""
    return _EVERYONE.sub(lambda match: f"@{ZERO_WIDTH_SPACE}{match.group(1)}", text)


def neutralise_mentions(text: str) -> str:
    """Take the ping out of a text and replace what other servers could not resolve.

    `@everyone` and `@here` get a zero width space (see `neutralise_everyone`), and a mention of a user, a role or a
    channel - which other servers show as a raw ID or "unknown" - becomes a plain word.
    """
    text = neutralise_everyone(text)
    text = _USER_MENTION.sub("@user", text)
    text = _ROLE_MENTION.sub("@role", text)
    return _CHANNEL_MENTION.sub("#channel", text)


_MASKED_LINK = re.compile(r"](\s*)\(")


def break_masked_links(text: str) -> str:
    """Make it impossible to write a link with a text of one's own: `[Steam](https://other.example)` shows `Steam` and leads
    anywhere. The two characters that make it one, `](`, get a zero width space between them (the text looks the same);
    the address stays as it was written, as a plain link that anybody can see and that the link protection has looked at."""
    return _MASKED_LINK.sub(lambda match: f"]{match.group(1)}{ZERO_WIDTH_SPACE}(", text)


def safe_text(text: str) -> str:
    """The text of a message as the other servers get it: no ping, no mention nobody can resolve and no link with a text of
    its own - and nothing around it."""
    return break_masked_links(neutralise_mentions(text)).strip()


def message_text(message: Message) -> str:
    """The text of a message of a user, safe to be shown on other servers.

    Mentions are resolved to names where the bot knows them (`Message.clean_content`) and made harmless otherwise.
    """
    return safe_text(message.clean_content)


def shorten(text: str, limit: int, mark: str = "…") -> str:
    """`text` cut to `limit` characters, with an ellipsis (`mark`) if something was cut."""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(mark))].rstrip() + mark


def present(values: Iterable[str | None]) -> list[str]:
    """The values that are there - neither `None` nor empty - in their order (a link may have no picture, no title ...)."""
    found: list[str] = []
    for value in values:
        if value:
            found.append(value)
    return found


def excerpt(text: str, limit: int = 120) -> str:
    """A one-line quote of a text for the reply preview: the first line, shortened, without markdown that would show
    up as formatting, links or mentions inside the quote."""
    first: str = next((line.strip() for line in neutralise_mentions(text).splitlines() if line.strip()), "")
    plain: str = re.sub(r"https?://\S+", "", first)
    plain = re.sub(r"[*_~`|>#]", "", plain)
    return shorten(" ".join(plain.split()), limit)
