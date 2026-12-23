import re
from typing import Any

from discord import Colour, MediaGalleryItem, SeparatorSpacing
from discord.ui import Container, LayoutView, MediaGallery, Section, Separator, TextDisplay, Thumbnail

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import neutralise_mentions, present, shorten
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import (
    EMBED_FOOTER_NAME_LIMIT,
    MESSAGE_AVATAR_SIZE,
    MESSAGE_COMPACT_AVATAR_SIZE,
    MESSAGE_EMBED_COLOUR,
    MESSAGE_THUMBNAIL_SIZE,
    RANK_PLACEHOLDER_LEVEL,
    RANK_PLACEHOLDER_NAME,
)
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.shared import (
    BLANK_LINE,
    PROFILE_URL,
    attachment_note,
    avatar_reference,
    files_to_upload,
    has_status_avatar,
    invite_numbers,
    is_spoiler,
    link_blocks,
    link_line,
    media_references,
    plain_title,
    reply_field,
    reply_line,
    sender_line,
    server_description,
    server_footer,
    share_header,
    shared_cards,
)
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard

BIG_PICTURE_KINDS: frozenset[str] = frozenset({"youtube", "twitch", "tiktok"})
"""Links of these kinds show their picture large below the title (it is a video); any other picture of a link stands small
beside its title."""
_ADDRESS: re.Pattern[str] = re.compile(r"://|www\.|discord(?:app)?\.(?:gg|com/invite)/", re.IGNORECASE)
"""What Discord makes a link of."""


class _SizedThumbnail(Thumbnail[LayoutView]):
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


def _rank(language: SupportedLanguage) -> str:
    """The rank of the author."""
    # TODO(rank system): there is none yet, so every user gets the same placeholder rank and level (see `config`).
    return translate(language, "global_chat.message.rank", rank=RANK_PLACEHOLDER_NAME, level=RANK_PLACEHOLDER_LEVEL)


def _name_link(message: ChatMessage, language: SupportedLanguage) -> str:
    """The name of the author as a link to their profile."""
    title: str = translate(language, "global_chat.message.title", name=plain_title(neutralise_mentions(message.author.name)))
    return f"[{title}]({PROFILE_URL.format(user_id=message.author.user_id)})"


def _header(message: ChatMessage, language: SupportedLanguage) -> str:
    """The rank of the author and, below it, their name as a link to their profile."""
    return f"-# {_rank(language)}\n### {_name_link(message, language)}"


def _server_label(stats: ServerStats) -> str:
    """The name of a server as it stands in a text: without anything that formats the text or pings. A name with an address
    in it is shown as code, so that it is no link."""
    name: str = neutralise_mentions(shorten(stats.name, EMBED_FOOTER_NAME_LIMIT))
    if _ADDRESS.search(name):
        shown: str = name.replace("`", "'")
        return f"`{shown}`"
    return plain_title(name)


def _server_block(message: ChatMessage, language: SupportedLanguage) -> str:
    """Below the line: the link to join the server, which server the message comes from and what that server is about -
    empty if neither link nor server is known."""
    lines: list[str] = []
    if message.invite_url:
        lines.append(translate(language, "global_chat.message.links.server", url=message.invite_url) + "\n")
    origin = message.origin
    if origin is not None:
        line: str = server_footer(origin, language, name=_server_label(origin), section="server_line")
        lines.append(f"-# {line}")
        lines.append(f"-# {server_description(language)}")
    return "\n".join(lines)


def _compact_footer(message: ChatMessage, language: SupportedLanguage) -> str:
    """One line: the link to join the server and beside it which server the message comes from and how big it is."""
    join: str | None = None
    if message.invite_url:
        join = translate(language, "global_chat.message.links.server", url=message.invite_url)
    origin = message.origin
    server: str | None = None
    if origin is not None:
        server = server_footer(origin, language, name=_server_label(origin), section="server_line")
    return " · ".join(present((join, server)))


def _content(message: ChatMessage, references: list[str], language: SupportedLanguage) -> str:
    """The text of a message - or what says that it has none but something to look at - in half of what a message of
    components may hold at most."""
    content: str = message.content
    if not content and references:
        content = attachment_note(references, language)
    return shorten(content, MAX_V2_TOTAL_TEXT_LENGTH // 2)


def _add_galleries(container: Container, references: list[str]) -> None:
    """The media of a message, below what is in the container already."""
    for start in range(0, len(references), MAX_V2_MEDIA_GALLERY_ITEMS):
        items = references[start : start + MAX_V2_MEDIA_GALLERY_ITEMS]
        container.add_item(MediaGallery(*(MediaGalleryItem(item, spoiler=is_spoiler(item)) for item in items)))


def _outgoing(container: Container, message: ChatMessage, design: MessageDesign, heading: str | None) -> OutgoingMessage:
    """The container as the message that is sent, with `heading` as a line above it."""
    view: LayoutView = LayoutView(timeout=None)
    if heading:
        view.add_item(TextDisplay(heading))
    view.add_item(container)
    return OutgoingMessage(
        view=view, files=files_to_upload(message), design=design, status_avatar=has_status_avatar(message)
    )


def _card_text(card: LinkCard | InviteCard, language: SupportedLanguage, room: int) -> str:
    """What was shared, its title as a link and - for a server - how big it is, in `room` characters."""
    header: str = share_header(card, language)
    numbers: str = ""
    if isinstance(card, InviteCard) and (parts := invite_numbers(card, language)):
        numbers = f"\n-# {' · '.join(parts)}"
    return f"{header}\n**{link_line(card, room - len(header) - len(numbers) - 5)}**{numbers}"


def _above_the_line(
    reply: str | None, cards: list[LinkCard | InviteCard], sent_by: str, language: SupportedLanguage, room: int
) -> list[Section | TextDisplay | MediaGallery]:
    """What stands between the message and the line: whom it answers, its links and invites (`room` characters for each)
    and who sent it. Texts that follow each other are one block with a blank line between them; a link or invite with a
    picture has it below (a video) or beside its text. Who sent the message always has a blank line above."""
    parts: list[Section | TextDisplay | MediaGallery] = []
    texts: list[str] = [] if reply is None else [reply]
    for card in cards:
        text: str = _card_text(card, language, room)
        picture: str | None = card.icon_url if isinstance(card, InviteCard) else card.image_url
        if picture is None:
            texts.append(text)
        elif isinstance(card, LinkCard) and card.kind in BIG_PICTURE_KINDS:
            parts.append(TextDisplay("\n\n".join([*texts, text])))
            parts.append(MediaGallery(MediaGalleryItem(picture)))
            texts = []
        else:
            if texts:
                parts.append(TextDisplay("\n\n".join(texts)))
                texts = []
            parts.append(Section(TextDisplay(text), accessory=_SizedThumbnail(picture)))
    if texts:
        parts.append(TextDisplay("\n\n".join([*texts, sent_by])))
    else:
        parts.append(TextDisplay(f"{BLANK_LINE}\n{sent_by}"))
    return parts


def render_container(message: ChatMessage, language: SupportedLanguage, *, heading: str | None = None) -> OutgoingMessage:
    """The container design: beside the picture of the author their rank, their name and the text; below it the media, then
    whom they answer, what they shared and who sent it and, below a line, the server it comes from. Links are plain text
    links (no buttons). `heading` is a line above the container (the note of a mention by direct message).

    Everybody sees the same message, only the texts around it follow the language of the server that receives it.
    """
    avatar: str | None = avatar_reference(message)
    reply: str | None = None
    if message.reply is not None:
        title, value = reply_field(message.reply, language, bold=True)
        reply = f"{title}\n{value}"
    sent_by: str = sender_line(message, language)
    server: str = _server_block(message, language)
    references: list[str] = media_references(message)
    content: str = _content(message, references, language)
    header: str = _header(message, language)
    opening: str = f"{header}\n{content}" if content else header

    container: Container = Container(accent_colour=Colour(MESSAGE_EMBED_COLOUR))
    if avatar:
        picture = _SizedThumbnail(avatar, picture_size=MESSAGE_AVATAR_SIZE)
        container.add_item(Section(TextDisplay(opening), accessory=picture))
    else:
        container.add_item(TextDisplay(opening))

    _add_galleries(container, references)

    cards: list[LinkCard | InviteCard] = shared_cards(message)
    # (every link or invite and who sent the message follow a blank line)
    used: int = len(opening) + len(reply or "") + len(sent_by) + len(server) + len(heading or "") + 2 * len(cards) + 2
    room: int = (MAX_V2_TOTAL_TEXT_LENGTH - used) // max(len(cards), 1)
    if reply is not None or cards:
        container.add_item(Separator(visible=False, spacing=SeparatorSpacing.small))
    for part in _above_the_line(reply, cards, sent_by, language, room):
        container.add_item(part)

    if server:
        container.add_item(Separator())
        origin = message.origin
        if origin is not None and origin.icon_url:
            container.add_item(Section(TextDisplay(server), accessory=_SizedThumbnail(origin.icon_url)))
        else:
            container.add_item(TextDisplay(server))

    return _outgoing(container, message, MessageDesign.CONTAINER, heading)


def render_container_compact(
    message: ChatMessage, language: SupportedLanguage, *, heading: str | None = None
) -> OutgoingMessage:
    """The compact container design: one line with the name and the level of the author, below it whom they answer, the text
    and a line per shared link or invite - a blank line between these parts - and their small picture beside all that; then
    the media, who sent the message and, below a line, the link to join the server with the name and the numbers of the
    server. `heading` is a line above the container."""
    references: list[str] = media_references(message)
    sent_by: str = f"{BLANK_LINE}\n{sender_line(message, language)}"
    footer: str = _compact_footer(message, language)
    # TODO(rank system): there is none yet, so every user gets the same placeholder level (see `config`).
    title: str = translate(
        language,
        "global_chat.message.author_compact",
        name=f"**{_name_link(message, language)}**",
        level=RANK_PLACEHOLDER_LEVEL,
    )
    answered: str | None = None if message.reply is None else reply_line(message.reply, language)
    top: str = "\n".join(present((title, answered)))
    content: str = _content(message, references, language)
    said: str = ("\n\n" if answered else "\n").join(present((top, content)))

    cards: list[LinkCard | InviteCard] = shared_cards(message)
    used: int = len(said) + len(sent_by) + len(footer) + len(heading or "") + len("\n\n")
    links: str = "\n".join(link_blocks(cards, language, MAX_V2_TOTAL_TEXT_LENGTH - used, between=" "))
    opening: str = "\n\n".join(present((said, links)))

    container: Container = Container(accent_colour=Colour(MESSAGE_EMBED_COLOUR))
    avatar: str | None = avatar_reference(message)
    if avatar:
        picture = _SizedThumbnail(avatar, picture_size=MESSAGE_COMPACT_AVATAR_SIZE)
        container.add_item(Section(TextDisplay(opening), accessory=picture))
    else:
        container.add_item(TextDisplay(opening))
    _add_galleries(container, references)
    container.add_item(TextDisplay(sent_by))
    if footer:
        container.add_item(Separator())
        container.add_item(TextDisplay(footer))

    return _outgoing(container, message, MessageDesign.CONTAINER_COMPACT, heading)
