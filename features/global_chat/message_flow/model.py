from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from discord import ClientUser

from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.outgoing import OutgoingFile


@dataclass(frozen=True, slots=True)
class BotIdentity:
    """The bot itself, as a custom design can name it."""

    user_id: int
    name: str


def bot_identity(user: ClientUser | None) -> BotIdentity | None:
    """Who the bot is (`None` before it has logged in)."""
    return None if user is None else BotIdentity(user.id, user.name)


@dataclass(frozen=True, slots=True)
class ChatAuthor:
    """Who wrote a message, as the other servers see them."""

    user_id: int
    name: str
    avatar_url: str | None
    username: str | None = None
    """The name of the account (`name` is the name that is shown - the display name); `None` if it is not known."""
    nicknamed: bool = False
    """`name` is a nickname the user chose: a mention of them would show another one."""
    profile_link: bool = True
    """Whether the name may link to the profile of the user (they can switch that off)."""
    level: int = 1
    """The level of the user in the Global-Chat (it says which rank they have)."""
    level_up: bool = False
    """Whether the message is the one that takes them to that level: it says so beside it."""
    colour: int | None = None
    """The colour the user chose for the bar of their messages (it counts only if their rank lets them)."""
    rank_name: str | None = None
    """What the user calls their rank (it counts only if their rank lets them)."""


@dataclass(frozen=True, slots=True)
class ReplyPreview:
    """The message a message answers, reduced to what is shown above the answer."""

    author_name: str | None
    """`None` if the message is not available any more (deleted, or older than the retention)."""
    excerpt: str
    placeholder: str | None = None
    """What is shown when there is no text: `image` or `attachment` (written in the language of the server that shows it)."""


@dataclass(frozen=True, slots=True)
class Mention:
    """A user a message mentions - the one who is told about it by DM."""

    user_id: int
    on_origin: bool
    """The user is a member of the server the message was written on (so the link to it leads somewhere for them)."""


@dataclass(frozen=True, slots=True)
class LinkLook:
    """What Discord's own preview of a link shows - for the design that shows a link the way Discord does."""

    site: str = ""
    """The name of the site, small above everything."""
    author: str = ""
    title: str = ""
    """The title of the page; empty for a preview that has none (a post of X names its author instead)."""
    description: str = ""
    picture: str | None = None
    large: bool = False
    """The picture is shown large below the text (a video, a "large card"), else small beside it."""
    colour: int | None = None
    """The colour of the bar at the side, `None` if the site names none."""


@dataclass(frozen=True, slots=True)
class LinkCard:
    """The preview of a link: the title of the page, what kind of site it is (`kind`, see `links.site_kind`) and, for a
    video, its thumbnail (`image_url`, shown as a picture of the message)."""

    url: str
    title: str
    kind: str = "link"
    image_url: str | None = None
    exact: bool = False
    """Title and picture come from the API of the site itself: there is nothing Discord's preview could tell better."""
    look: LinkLook | None = None
    """What else is known about the preview, `None` if nothing but the above is."""


@dataclass(frozen=True, slots=True)
class InviteCard:
    """The preview of a Discord invite: the server behind it and how many are on it (`members`) and online."""

    url: str
    name: str
    members: int | None = None
    online: int | None = None
    icon_url: str | None = None
    """The picture of the server, `None` if it has none."""
    created: int | None = None
    """When the server was made (Unix time)."""


def linked_media(attachments: Iterable[Mapping[str, Any]] | None) -> tuple[str, ...]:
    """Of what is stored about the media of a message: those that a link of its text stands for."""
    found: list[str] = []
    for item in attachments or ():
        if item.get("source") == "link" and item.get("url"):
            found.append(str(item["url"]))
    return tuple(found)


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """A user message of the Global-Chat, ready to be shown on every server. A design turns it into what is sent."""

    message_id: int
    author: ChatAuthor
    content: str
    origin: ServerStats | None = None
    """The statistics of the server it was written on (the header of the message)."""
    invite_url: str | None = None
    """The permanent invite of that server - the "Join server" link."""
    files: tuple[OutgoingFile, ...] = ()
    """Media that were uploaded with the message; the layout refers to them as `attachment://<filename>`."""
    media_urls: tuple[str, ...] = ()
    """Media that live somewhere else (a direct link to an image or a GIF)."""
    link_media: tuple[str, ...] = ()
    """Those of `media_urls` that a link of the text stands for (a message that is only such a link shows no text)."""
    reply: ReplyPreview | None = None
    follows_author: bool = False
    """The message before it in the chat is by the same person from the same server, a short while ago: Discord shows name
    and picture only above that one."""
    cards: tuple[LinkCard | InviteCard, ...] = ()
    """Previews of the links and invites in the text, for embeds and layouts (Discord only unfurls what stands in the text
    of a message)."""
    avatar_file: OutgoingFile | None = None
    """The picture of the author as it is drawn for a message, uploaded with a new message (`STATUS_AVATAR_FILENAME`);
    `None` shows the plain picture."""
    avatar_icon_file: OutgoingFile | None = None
    """`avatar_file` in the shape for a small round icon; a message is sent with one of the two."""
    avatar_attached: bool = False
    """The copy that is edited carries that picture already: it is referred to, not uploaded again."""
    bot: BotIdentity | None = None
    """The bot, for the designs that name it."""
