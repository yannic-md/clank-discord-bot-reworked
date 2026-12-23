from dataclasses import dataclass

from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.outgoing import OutgoingFile


@dataclass(frozen=True, slots=True)
class ChatAuthor:
    """Who wrote a message, as the other servers see them."""

    user_id: int
    name: str
    avatar_url: str | None
    username: str | None = None
    """The name of the account (`name` is the name that is shown - the display name); `None` if it is not known."""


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
class LinkCard:
    """The preview of a link: the title of the page, what kind of site it is (`kind`, see `links.site_kind`) and, for a
    video, its thumbnail (`image_url`, shown as a picture of the message)."""

    url: str
    title: str
    kind: str = "link"
    image_url: str | None = None
    exact: bool = False
    """Title and picture come from the API of the site itself: there is nothing Discord's preview could tell better."""


@dataclass(frozen=True, slots=True)
class InviteCard:
    """The preview of a Discord invite: the server behind it and how many are on it (`members`) and online."""

    url: str
    name: str
    members: int | None = None
    online: int | None = None
    icon_url: str | None = None
    """The picture of the server, `None` if it has none."""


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
    reply: ReplyPreview | None = None
    cards: tuple[LinkCard | InviteCard, ...] = ()
    """Previews of the links and invites in the text (a message of a webhook does not unfurl them by itself)."""
    avatar_file: OutgoingFile | None = None
    """The picture of the author as it is drawn for a message, uploaded with a new message (`STATUS_AVATAR_FILENAME`);
    `None` shows the plain picture."""
    avatar_icon_file: OutgoingFile | None = None
    """`avatar_file` in the shape for a small round icon; a message is sent with one of the two."""
    avatar_attached: bool = False
    """The copy that is edited carries that picture already: it is referred to, not uploaded again."""
