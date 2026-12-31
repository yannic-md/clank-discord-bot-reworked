import re
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

TEXT_VARIABLES: tuple[str, ...] = (
    "user",
    "user.mention",
    "user.name",
    "user.username",
    "user.id",
    "user.rank",
    "user.rank_emoji",
    "user.level",
    "user.profile",
    "server",
    "server.invite",
    "server.join",
    "server.name",
    "server.members",
    "server.online",
    "server.bots",
    "server.stats",
    "server.description",
    "sent_by",
    "bot",
    "bot.invite",
    "bot.name",
    "message",
    "reply",
    "reply.title",
    "reply.text",
    "links",
    "media",
)
"""The placeholders that stand in a text. `{user}` is the mention, `{server}` and `{bot}` are the invites, `{server.join}` is
the link "Join server" the other designs show, `{server.stats}` the members and bots as they show them and `{sent_by}` the
line that says who sent the message. `{user.profile}` is the address of the author's profile; `{reply.title}` and
`{reply.text}` are the two halves of `{reply}`, as the fields of an embed take them."""
PICTURE_VARIABLES: tuple[str, ...] = ("user.avatar", "user.avatar_original", "server.icon", "user.rank_icon")
"""The placeholders that stand where a builder asks for a picture: the drawn picture of the author (with the online status on
it), the one Discord has, the picture of the server and the one of the rank of the author."""
ONCE_VARIABLES: tuple[str, ...] = ("message", "reply", "reply.title", "reply.text", "links", "media")
"""Placeholders for a whole part of a message: each may stand in a template once."""

REQUIRED: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("user.name", ("user.name",)),
    ("sent_by", ("sent_by",)),
    ("server.name", ("server.name",)),
    ("server.invite", ("server.invite", "server", "server.join")),
    ("message", ("message",)),
    ("user.avatar", ("user.avatar", "user.avatar_original")),
)
"""What every template has to show - what every other design shows too - and the placeholders that do it. The first name is
the one an error message gives."""

PLACEHOLDER: re.Pattern[str] = re.compile(r"\{([A-Za-z][\w.]*)}")
"""Anything that looks like a placeholder: a name in curly braces."""

_STAND_IN_URL: str = "https://cdn.discordapp.com/embed/avatars/{number}.png?clank={name}"
PROFILE_STAND_IN: str = "https://discord.com/users/0?clank=user.profile"
"""What the builder puts in where a link is asked for and `{user.profile}` is given (it takes real addresses only)."""
STAND_INS: dict[str, str] = {
    **{f"{{{name}}}": _STAND_IN_URL.format(number=number, name=name) for number, name in enumerate(PICTURE_VARIABLES)},
    "{user.profile}": PROFILE_STAND_IN,
}
"""What the builder puts in for a placeholder where it asks for an address: for a picture one of Discord's that stands in
for it (the builder shows real pictures only), with the placeholder written into its address."""

_ESCAPED: re.Pattern[str] = re.compile(r"\\[`|\[\]()\\]")
# what Discord does not show as it is written: code, spoilers and the address behind a link
_HIDDEN: re.Pattern[str] = re.compile(r"```[\s\S]*?```|``[\s\S]*?``|`[^`]*`|\|\|[\s\S]*?\|\||(?<=])\([^)]*\)")
_DOUBLE_DOT: re.Pattern[str] = re.compile(r"([·•])(?:\s*[·•])+")
_LOOSE_DOT: re.Pattern[str] = re.compile(r"^(\s*(?:-# |> )?)\s*[·•]\s*|\s*[·•]\s*$")


def used_variables(text: str) -> list[str]:
    """The names of the placeholders of a text, in the order they stand in it."""
    return PLACEHOLDER.findall(text)


def visible_variables(text: str) -> list[str]:
    """The names of the placeholders that are shown: not inside code or a spoiler and not in the address of a link."""
    return used_variables(_HIDDEN.sub(" ", _ESCAPED.sub(" ", text)))


def picture_name(address: str | None) -> str | None:
    """The picture placeholder an address stands for (the stand-in of the builder, or the placeholder itself)."""
    if not address:
        return None
    text: str = address.strip()
    name: str = text[1:-1] if text.startswith("{") and text.endswith("}") else ""
    if not name and text.startswith(_STAND_IN_URL.split("{", 1)[0]):
        name = parse_qs(urlsplit(text).query).get("clank", [""])[0]
    return name if name in PICTURE_VARIABLES else None


def _fill_line(line: str, value_of: Callable[[str], str | None]) -> tuple[str, list[str]]:
    """A line with its placeholders replaced, and what stands where each of them was."""
    values: list[str] = []

    def replace(match: re.Match[str]) -> str:
        value: str | None = value_of(match[1])
        shown: str = match[0] if value is None else value
        values.append(shown)
        return shown

    return PLACEHOLDER.sub(replace, line), values


def fill(text: str, value_of: Callable[[str], str | None]) -> str:
    """`text` with its placeholders replaced by `value_of(name)` (`None` leaves one as it is).

    A line in which no placeholder has a value (no answer, no links, no invite) goes, with the words around them; where
    only some have none, a dot that was to set them apart goes too."""
    lines: list[str] = []
    dropped: bool = False
    for line in text.split("\n"):
        filled, values = _fill_line(line, value_of)
        if values and not any(values):
            dropped = True
            continue
        if "" in values:
            filled = _LOOSE_DOT.sub(r"\1", _DOUBLE_DOT.sub(r"\1", filled))
        lines.append(filled)
    if dropped:  # (the blank lines of the template close up - those inside a value are its own)
        lines = [line for index, line in enumerate(lines) if line or (index and lines[index - 1])]
    return "\n".join(lines).strip("\n")
