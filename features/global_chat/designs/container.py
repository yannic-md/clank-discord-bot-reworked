import re
from typing import Any

from discord import Colour, MediaGalleryItem, SeparatorSpacing
from discord.ui import Container, LayoutView, MediaGallery, Section, Separator, TextDisplay, Thumbnail

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import neutralise_mentions, shorten
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import (
    EMBED_FOOTER_NAME_LIMIT,
    MESSAGE_AVATAR_SIZE,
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
    link_line,
    media_references,
    plain_title,
    reply_field,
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


def _header(message: ChatMessage, language: SupportedLanguage) -> str:
    """The rank of the author and, below it, their name as a link to their profile."""
    # TODO(rank system): there is none yet, so every user gets the same placeholder rank and level (see `config`).
    rank: str = translate(language, "global_chat.message.rank", rank=RANK_PLACEHOLDER_NAME, level=RANK_PLACEHOLDER_LEVEL)
    title: str = translate(language, "global_chat.message.title", name=plain_title(neutralise_mentions(message.author.name)))
    profile: str = PROFILE_URL.format(user_id=message.author.user_id)
    return f"-# {rank}\n### [{title}]({profile})"


def _server_label(stats: ServerStats) -> str:
    """The name of a server as it stands in a text: without anything that formats the text or pings. A name with an address
    in it is shown as code, so that it is no link."""
    name: str = neutralise_mentions(shorten(stats.name, EMBED_FOOTER_NAME_LIMIT))
    if _ADDRESS.search(name):
        shown: str = name.replace("`", "'")
        return f"`{shown}`"
    return plain_title(name)


def _sent_by(message: ChatMessage, language: SupportedLanguage) -> str:
    """Who sent the message."""
    account: str = neutralise_mentions((message.author.username or message.author.name).replace("`", "'"))
    return translate(language, "global_chat.message.sent_by", username=account)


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
    sent_by: str = _sent_by(message, language)
    server: str = _server_block(message, language)
    references: list[str] = media_references(message)
    content: str = message.content
    if not content and references:
        content = attachment_note(references, language)
    content = shorten(content, MAX_V2_TOTAL_TEXT_LENGTH // 2)
    header: str = _header(message, language)
    opening: str = f"{header}\n{content}" if content else header

    container: Container = Container(accent_colour=Colour(MESSAGE_EMBED_COLOUR))
    if avatar:
        picture = _SizedThumbnail(avatar, picture_size=MESSAGE_AVATAR_SIZE)
        container.add_item(Section(TextDisplay(opening), accessory=picture))
    else:
        container.add_item(TextDisplay(opening))

    for start in range(0, len(references), MAX_V2_MEDIA_GALLERY_ITEMS):
        items = references[start : start + MAX_V2_MEDIA_GALLERY_ITEMS]
        container.add_item(MediaGallery(*(MediaGalleryItem(item, spoiler=is_spoiler(item)) for item in items)))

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

    view: LayoutView = LayoutView(timeout=None)
    if heading:
        view.add_item(TextDisplay(heading))
    view.add_item(container)

    return OutgoingMessage(
        view=view,
        files=files_to_upload(message),
        design=MessageDesign.CONTAINER,
        status_avatar=has_status_avatar(message),
    )
