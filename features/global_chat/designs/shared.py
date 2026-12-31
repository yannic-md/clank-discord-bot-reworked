import re
from typing import Any
from urllib.parse import urlsplit

from discord import Colour, Embed, MediaGalleryItem
from discord.ui import Container, LayoutView, MediaGallery, Thumbnail

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import neutralise_everyone, neutralise_mentions, shorten
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import (
    EMBED_FOOTER_NAME_LIMIT,
    EMBED_GALLERY_MAX,
    IMAGE_EXTENSIONS,
    LINK_MAX_CARDS,
    LINK_TITLE_MAX_CHARS,
    LINK_TITLE_MIN_CHARS,
    MESSAGE_THUMBNAIL_SIZE,
    REPLY_EXCERPT_LENGTH,
    REPLY_NAME_LIMIT,
    SPOILER_PREFIX,
    STATUS_AVATAR_FILENAME,
    VIDEO_EXTENSIONS,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.levels.ranks import bar_colour, begins_a_rank
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard, ReplyPreview
from features.misc.builder.formatting import format_number

PROFILE_URL: str = "https://discord.com/users/{user_id}"
"""The name of the author links to their profile (unless they switched that off, see `profile_url`)."""
GALLERY_URL: str = "https://clank.dev"
"""The website of the bot: the address that embeds share to be one gallery, where the profile of the author is not to be
linked (the title of an embed that has one links there then)."""
ATTACHMENT_SCHEME: str = "attachment://"
BIG_PICTURE_KINDS: frozenset[str] = frozenset({"youtube", "twitch", "tiktok"})
"""Links of these kinds show their picture large below the title (it is a video); any other picture of a link stands small
beside its title."""
BLANK_LINE: str = "\u2800"
"""A character that is drawn as nothing and is no space (Discord cuts those off): a line of it is a blank line that stays."""


_ADDRESS: re.Pattern[str] = re.compile(r"://|www\.|discord(?:app)?\.(?:gg|com/invite)/", re.IGNORECASE)
"""What Discord makes a link of."""


def profile_url(message: ChatMessage) -> str | None:
    """The address the name of the author links to, `None` if they switched that off."""
    if not message.author.profile_link:
        return None
    return PROFILE_URL.format(user_id=message.author.user_id)


class SizedThumbnail(Thumbnail[LayoutView]):
    """A picture beside a text, in one of Discord's sizes."""

    def __init__(self, media: str, *, picture_size: int = MESSAGE_THUMBNAIL_SIZE) -> None:
        """A picture of `media` in the size `picture_size`."""
        super().__init__(media)
        self.picture_size: int = picture_size

    # TODO(discord.py): discord.py does not officially support the `size` of a thumbnail yet (Discord added it to its API
    #  in December 2026), so it is added to what is sent by hand. Once discord.py supports it, it has to be integrated
    #  differently: remove this class and hand the size to `Thumbnail` the official way.
    def to_component_dict(self) -> dict[str, Any]:
        """The thumbnail as it is sent, with its size."""
        return {**super().to_component_dict(), "size": self.picture_size}


def with_level_up(line: str, message: ChatMessage, language: SupportedLanguage) -> str:
    """`line`, which ends with the level of the author, with the note that this message reached it - if it did. Where a
    rank begins at that level, the note is about the rank."""
    if not message.author.level_up:
        return line
    key: str = "rank_up" if begins_a_rank(message.author.level) else "level_up"
    return translate(language, f"global_chat.message.{key}", line=line)


def accent_of(message: ChatMessage) -> Colour:
    """The colour of the bar beside a message: the one of the rank of its author, or the one they chose."""
    return Colour(bar_colour(message.author.level, message.author.colour))


def has_status_avatar(message: ChatMessage) -> bool:
    """Whether the drawn picture of the author goes with the message (uploaded with it, or already on the copy that is
    edited)."""
    return message.avatar_file is not None or message.avatar_attached


def avatar_reference(message: ChatMessage) -> str | None:
    """Where the picture of the author comes from: the drawn one or else the plain one."""
    if has_status_avatar(message):
        return f"{ATTACHMENT_SCHEME}{STATUS_AVATAR_FILENAME}"
    return message.author.avatar_url


def files_to_upload(message: ChatMessage, *, as_icon: bool = False) -> tuple[OutgoingFile, ...]:
    """What is uploaded with a message: its own files and the drawn picture of the author - `as_icon` in the shape for a
    small round icon."""
    picture: OutgoingFile | None = (message.avatar_icon_file or message.avatar_file) if as_icon else message.avatar_file
    return message.files if picture is None else (*message.files, picture)


def sender_line(
    message: ChatMessage, language: SupportedLanguage, *, beside: bool = False, profile: str | None = None
) -> str:
    """Who sent the message, by the name of the account: a small line of its own, or - `beside` something else - the words
    alone. With `profile` the name links there, without a card for the link. Every design has to show this: without it
    there could be trouble with Discord."""
    account: str = neutralise_mentions((message.author.username or message.author.name).replace("`", "'"))
    key: str = "sent_by_beside" if beside else "sent_by"
    line: str = translate(language, f"global_chat.message.{key}", username=account)
    if profile is None:
        return line
    return line.replace(f"`{account}`", f"[`{account}`](<{profile}>)")


def server_footer(
    stats: ServerStats, language: SupportedLanguage, *, name: str | None = None, section: str = "footer"
) -> str:
    """The line that says where a message comes from: the server and how many members and bots it has (the bot count is
    left out while it is not known). `name` is how the name of the server is shown, if not as it is. `section` names the
    texts of the line: `footer` (the footer of an embed, plain text) or `server_line` (a text, the numbers are code)."""
    shown: str = server_name(stats) if name is None else name
    members: str = format_number(language, stats.member_count)
    if stats.bot_count is None:
        return translate(language, f"global_chat.message.{section}.members_only", server=shown, members=members)

    bots: str = format_number(language, stats.bot_count)
    return translate(language, f"global_chat.message.{section}.with_bots", server=shown, members=members, bots=bots)


def description_line(stats: ServerStats, language: SupportedLanguage) -> str | None:
    """The line below the name of a server that says what it is about, `None` while there is nothing to say."""
    if not stats.description:
        return None
    return translate(language, "global_chat.message.server_description", text=stats.description)


def server_name(stats: ServerStats) -> str:
    """The name of a server as other servers may show it: not too long and without a ping."""
    return neutralise_mentions(shorten(stats.name, EMBED_FOOTER_NAME_LIMIT))


def server_label(stats: ServerStats) -> str:
    """The name of a server as it stands in a text: without anything that formats the text or pings. A name with an address
    in it is shown as code, so that it is no link."""
    name: str = server_name(stats)
    if _ADDRESS.search(name):
        shown: str = name.replace("`", "'")
        return f"`{shown}`"
    return plain_title(name)


def reply_field(reply: ReplyPreview, language: SupportedLanguage, *, bold: bool = False) -> tuple[str, str]:
    """The name and the quote of what a message answers: whom, and a quote of the message - or that the message is gone.
    The name of the user and the quote are texts of users: nothing in them formats the text. `bold` gives whom in bold
    (for a text; the name of a field of an embed is bold by itself)."""
    key: str = "heading" if bold else "title"
    if reply.author_name is None:
        return (
            translate(language, f"global_chat.message.reply.{key}_gone"),
            translate(language, "global_chat.message.reply.gone"),
        )

    title: str = translate(language, f"global_chat.message.reply.{key}", name=fit_title(reply.author_name, REPLY_NAME_LIMIT))
    return title, translate(language, "global_chat.message.reply.excerpt", text=_quoted_text(reply, language))


def reply_line(reply: ReplyPreview, language: SupportedLanguage) -> str:
    """`reply_field` in one line, for the compact designs."""
    if reply.author_name is None:
        return translate(language, "global_chat.message.reply.line_gone")
    name: str = fit_title(reply.author_name, REPLY_NAME_LIMIT)
    return translate(language, "global_chat.message.reply.line", name=name, text=_quoted_text(reply, language))


def _quoted_text(reply: ReplyPreview, language: SupportedLanguage) -> str:
    """What is quoted of the message that is answered: its text, or what it was."""
    if reply.excerpt:
        return fit_title(reply.excerpt, REPLY_EXCERPT_LENGTH + 30)  # (some room for what makes the text plain)
    if reply.placeholder:
        return translate(language, f"global_chat.message.placeholder.{reply.placeholder}")
    return "…"


#
#                                       NAMES AND TITLES
#


def link_target(url: str) -> str:
    """An address as it can stand in the brackets of a link: without a space or a bracket that would end it."""
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


# What a title may not contain as it is, and what stands there instead. The text of a link shows a backslash in front of a
# character as it is (`\|`, `\~`), so nothing is escaped: a character that would format or end the link is replaced by one
# that looks the same (or almost) and does neither.
_TITLE_LOOKALIKES: dict[int, str] = str.maketrans(
    {
        "*": "\u2217",
        "`": "'",
        "[": "(",
        "]": ")",
        "\\": "\uff3c",
        "<": "\u2039",
        ">": "\u203a",
    }  # (< > start a mention or an emoji)
)
# Characters nobody sees that change what is seen: controls, the marks that turn the direction of the text around (a name
# that reads `gpj.fdp` for `pdf.jpg`) and zero width characters. (The joiners of emoji and of some scripts stay.)
_INVISIBLE: re.Pattern[str] = re.compile(
    "[\u0000-\u001f\u007f-\u009f\u00ad\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)
_DOUBLE: re.Pattern[str] = re.compile(r"([~|])(?=\1)")  # `~~` is strike-through, `||` hides the text
_LONE_UNDERSCORE: re.Pattern[str] = re.compile(
    r"(?<![^\W_])_|_(?![^\W_])"
)  # (one inside a word, `snake_case`, is plain text)


def plain_title(title: str) -> str:
    """The title of a page on one line, without anything in it that formats the text, ends a link or makes a mention, and
    without any backslash or any character that turns the text around. Two of `~` or `|` in a row get a zero width space
    between them (so they are no strike-through or spoiler), and so does `@everyone` (it is no ping)."""
    text: str = _INVISIBLE.sub("", " ".join(title.split())).translate(_TITLE_LOOKALIKES)  # (a line break is a space first)
    text = neutralise_everyone(text)  # (after the zero width characters went: they must not take this one away again)
    text = _LONE_UNDERSCORE.sub("\uff3f", text)
    return _DOUBLE.sub("\\1\u200b", text)


def fit_title(title: str, room: int) -> str:
    """The title of a page (see `plain_title`), cut with an ellipsis so that it takes at most `room` characters."""
    limit: int = max(room, 1)
    while True:
        shown: str = plain_title(shorten(" ".join(title.split()), limit))
        if len(shown) <= room or limit <= 1:
            return shown
        limit -= len(shown) - room


#
#                                       LINKS AND INVITES
#


def shared_cards(message: ChatMessage) -> list[LinkCard | InviteCard]:
    """The links and invites of a message that are shown: links first, then invites, not more than `LINK_MAX_CARDS`."""
    shared: list[LinkCard | InviteCard] = []
    shared.extend(card for card in message.cards if isinstance(card, LinkCard))
    shared.extend(card for card in message.cards if isinstance(card, InviteCard))
    return shared[:LINK_MAX_CARDS]


def invite_numbers(card: InviteCard, language: SupportedLanguage) -> list[str]:
    """How many are online on the server of an invite and how many are on it (what is not known is left out)."""
    parts: list[str] = []
    if card.online is not None:
        parts.append(f"`🟢{format_number(language, card.online)}`")
    if card.members is not None:
        parts.append(f"`👥{format_number(language, card.members)}`")
    return parts


def invite_stats(card: InviteCard, language: SupportedLanguage) -> str:
    """`invite_numbers` as they stand beside the name of a server: `(🟢10 - 👥50)`, or nothing."""
    parts: list[str] = invite_numbers(card, language)
    return f"({' - '.join(parts)})" if parts else ""


def share_header(card: LinkCard | InviteCard, language: SupportedLanguage) -> str:
    """The line that says what was shared: a link, a YouTube video, a server invite ..."""
    kind: str = "invite" if isinstance(card, InviteCard) else card.kind
    return translate(language, f"global_chat.message.share.{kind}")


def link_blocks(
    cards: list[LinkCard | InviteCard], language: SupportedLanguage, room: int, *, between: str = "\n"
) -> list[str]:
    """What is said about the links and invites of a message, one block each, in `room` characters together: what was
    shared and - after `between` - the title of the page or the name of the server, as a link; beside the name of a server
    how big it is."""
    if not cards:
        return []

    each: int = (room - 2 * len(cards)) // len(cards)  # (every block follows a blank line)
    blocks: list[str] = []
    for card in cards:
        stats: str = ""
        if isinstance(card, InviteCard) and (numbers := invite_stats(card, language)):
            stats = f" {numbers}"
        header: str = share_header(card, language)
        space: int = each - len(header) - len(between) - len(stats)
        blocks.append(f"{header}{between}{link_line(card, space)}{stats}")
    return blocks


def link_line(card: LinkCard | InviteCard, space: int) -> str:
    """The title of a page or the name of a server as a link, cut to take at most `space` characters. An address so long
    that no title fits beside it leaves the title as plain text."""
    title: str = card.name if isinstance(card, InviteCard) else card.title
    target: str = link_target(card.url)
    title_room: int = space - len(target) - len("[]()")
    if title_room >= LINK_TITLE_MIN_CHARS:
        return f"[{fit_title(title, min(title_room, LINK_TITLE_MAX_CHARS))}]({target})"
    return fit_title(title, min(space, LINK_TITLE_MAX_CHARS))


#
#                                       PICTURES AND VIDEOS
#


def is_picture(reference: str) -> bool:
    """Whether a picture, GIF or sticker (`attachment://<file>` or an address) can be shown inside an embed: a video and a
    file that was sent as a spoiler cannot - they stay what they are, an attachment of the message."""
    if reference.startswith(ATTACHMENT_SCHEME):
        name: str = reference.removeprefix(ATTACHMENT_SCHEME)
        return not name.startswith(SPOILER_PREFIX) and name.lower().endswith(tuple(IMAGE_EXTENSIONS))
    return not urlsplit(reference).path.lower().endswith(tuple(VIDEO_EXTENSIONS))


def with_pictures(main: Embed, references: list[str], address: str | None) -> list[Embed]:
    """`main` with the pictures among `references` inside: embeds that share its address (`address`, which `main` has to
    have) are drawn by Discord as one gallery. Without an address, several pictures and `main` share `GALLERY_URL`.
    """
    pictures: list[str] = [reference for reference in references if is_picture(reference)][:EMBED_GALLERY_MAX]
    if address is None and len(pictures) > 1:
        address = main.url = GALLERY_URL
    if pictures:
        main.set_image(url=pictures[0])
    embeds: list[Embed] = [main]
    embeds.extend(Embed(url=address).set_image(url=picture) for picture in pictures[1:])
    return embeds


def is_video(reference: str) -> bool:
    """Whether a reference (`attachment://<file>` or an address) is a video, going by the end of its name."""
    path: str = urlsplit(reference.removeprefix(ATTACHMENT_SCHEME)).path
    return path.lower().endswith(tuple(VIDEO_EXTENSIONS))


def is_spoiler(reference: str) -> bool:
    """Whether a reference is a file that was sent as a spoiler."""
    return reference.startswith(f"{ATTACHMENT_SCHEME}{SPOILER_PREFIX}")


def media_references(message: ChatMessage) -> list[str]:
    """Everything a message carries to be looked at: its files (`attachment://<name>`) and the media that live elsewhere."""
    return [f"{ATTACHMENT_SCHEME}{file.filename}" for file in message.files] + list(message.media_urls)


def add_galleries(target: Container[LayoutView] | LayoutView, references: list[str]) -> None:
    """The media of a message as galleries, below what is there already."""
    for start in range(0, len(references), MAX_V2_MEDIA_GALLERY_ITEMS):
        items = references[start : start + MAX_V2_MEDIA_GALLERY_ITEMS]
        target.add_item(MediaGallery(*(MediaGalleryItem(item, spoiler=is_spoiler(item)) for item in items)))


def attachment_note(references: list[str], language: SupportedLanguage) -> str:
    """What a message without any text says instead, in italics: "Bild angehangen.." / "Bilder angehangen.." - for videos
    and for a mix of both "Video(s)" and "Datei(en)" in the same way."""
    videos: int = sum(1 for reference in references if is_video(reference))
    pictures: int = len(references) - videos
    if videos == 0:
        return translate(language, "global_chat.message.attached.image", count=pictures)
    if pictures == 0:
        return translate(language, "global_chat.message.attached.video", count=videos)
    return translate(language, "global_chat.message.attached.file", count=len(references))
