import re
from dataclasses import replace

from discord import MediaGalleryItem, SeparatorSpacing
from discord.ui import (
    ActionRow,
    Button,
    Container,
    LayoutView,
    MediaGallery,
    Section,
    Separator,
    TextDisplay,
    Thumbnail,
)

from core.discord_api.limits import MAX_V2_TOTAL_TEXT_LENGTH, MAX_WEBHOOK_USERNAME
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import present, shorten
from features.global_chat.config import LINK_CARD_COLOUR, LINK_DESCRIPTION_MAX_CHARS, LINK_MAX_CARDS, LINK_TITLE_MAX_CHARS
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.shared import (
    BIG_PICTURE_KINDS,
    BLANK_LINE,
    PROFILE_URL,
    SizedThumbnail,
    add_galleries,
    fit_title,
    link_line,
    media_references,
    reply_field,
    sender_line,
)
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard, LinkLook
from features.global_chat.previews.urls import is_gif_page, media_extension, preview_links, site_kind
from features.global_chat.previews.youtube import youtube_id, youtube_thumbnail
from features.global_chat.safety.link_safety import host_of, registered_domain
from features.misc.builder.formatting import format_number

# what Discord does not take in the name a webhook message is sent under (the nickname system has to refuse it too, see the
# TODO in `common.preferences`)
_REFUSED_IN_NAMES = re.compile(r"discord|clyde|```", re.IGNORECASE)
_REFUSED_NAMES: frozenset[str] = frozenset({"everyone", "here"})
_LONE_LINK = re.compile(r"https?://[^\s<>]+")
# links to Discord itself (a message, a profile) get no box while nothing is known about them
_DISCORD_SITES: frozenset[str] = frozenset({"discord.com", "discord.gg", "discordapp.com"})


def render_plain(message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The plain design: the text, below it the media and below those a box for every link and invite. A message that
    Discord shows right below one of the same author starts with a line, so the two do not run into each other."""
    text: str = plain_text(message, language)
    view: LayoutView = LayoutView(timeout=None)
    if message.follows_author:
        view.add_item(Separator(spacing=SeparatorSpacing.small))
    view.add_item(TextDisplay(text))
    add_galleries(view, [item for item in media_references(message) if not _hidden(item, message)])

    cards: list[LinkCard | InviteCard] = _boxed(message)
    room: int = (MAX_V2_TOTAL_TEXT_LENGTH - len(text)) // max(len(cards), 1)
    for card in cards:
        view.add_item(_invite_box(card, language) if isinstance(card, InviteCard) else _link_box(card, room))

    return OutgoingMessage(
        view=view,
        username=webhook_username(message, language),
        avatar_url=message.author.avatar_url,
        files=message.files,
        design=MessageDesign.PLAIN,
    )


def plain_text(message: ChatMessage, language: SupportedLanguage) -> str:
    """The text of the message: the line with the server and the sender, an empty line and then what was written - below
    whom it answers, if it is an answer."""
    quoted: str | None = None
    if message.reply is not None:  # (as in the container design: whom it answers and a quote)
        quoted = "\n".join(reply_field(message.reply, language, bold=True))
    said: str = "" if _is_only_a_picture(message) else shorten(message.content, MAX_V2_TOTAL_TEXT_LENGTH // 2)
    body: str = "\n".join(present((quoted, said)))
    return f"\n{BLANK_LINE}\n".join(present((_header(message, language), body)))


def webhook_username(message: ChatMessage, language: SupportedLanguage) -> str:
    """The name a message of this design is sent under: the author and the server it comes from, as far as Discord takes
    them."""
    fallback: str = translate(language, "global_chat.message.plain_author")
    name: str = _name_part(message.author.name) or _name_part(message.author.username or "") or fallback
    server: str = "" if message.origin is None else _name_part(message.origin.name)
    full: str = shorten(" · ".join(present((name, server))), MAX_WEBHOOK_USERNAME)
    return fallback if full.lower() in _REFUSED_NAMES else full


def _name_part(text: str) -> str:
    """`text` as a part of the name of a webhook message: without what Discord refuses there."""
    cleaned: str = _REFUSED_IN_NAMES.sub("", text)
    while cleaned != text:  # (what is cut out may put another one together)
        text, cleaned = cleaned, _REFUSED_IN_NAMES.sub("", cleaned)
    return " ".join(cleaned.split())


def _header(message: ChatMessage, language: SupportedLanguage) -> str:
    """The small line above the text: the link to join the server the message comes from and who sent it."""
    join: str | None = None
    if message.invite_url:
        join = translate(language, "global_chat.message.links.server", url=f"<{message.invite_url}>")
    profile: str = PROFILE_URL.format(user_id=message.author.user_id)
    return "-# " + " · ".join(present((join, sender_line(message, language, beside=True, profile=profile))))


def _hidden(address: str, message: ChatMessage) -> bool:
    """Whether the author wrote a link in angle brackets: then Discord shows no preview of it, and neither does the chat."""
    return f"<{address}>" in message.content


def _is_only_a_picture(message: ChatMessage) -> bool:
    """Whether the message is nothing but a link to what is shown below it: Discord leaves such a link out."""
    if _LONE_LINK.fullmatch(message.content.strip()) is None or message.cards:
        return False
    return len([url for url in message.media_urls if url in message.link_media]) == 1


def _page_text(text: str, room: int) -> str:
    """What a page says about itself, as it may stand in a box: nothing in it formats, pings or is a link."""
    lines: list[str] = []
    for line in text.splitlines():
        plain: str = fit_title(line, len(line) * 2)
        if plain:
            lines.append(f"\u200b{plain}" if plain.startswith(("#", "-#")) else plain)  # (no heading, no small print)
    return shorten("\n".join(lines).replace("://", ":\u200b//"), max(room, 1))


def _boxed(message: ChatMessage) -> list[LinkCard | InviteCard]:
    """What gets a box, not more than `LINK_MAX_CARDS`: every link of the message - with what is known about it, else by its
    address - and then its invites."""
    links: list[LinkCard] = [card for card in message.cards if isinstance(card, LinkCard)]
    covered: set[str] = {card.url for card in links}
    links += [_by_address(url) for url in preview_links(message.content) if url not in covered and _wants_box(url, message)]
    links.sort(key=lambda card: message.content.find(card.url))
    boxed: list[LinkCard | InviteCard] = [*links, *(card for card in message.cards if isinstance(card, InviteCard))]
    return [card for card in boxed if not _hidden(card.url, message)][:LINK_MAX_CARDS]


def _wants_box(url: str, message: ChatMessage) -> bool:
    """Whether a link nothing is known about gets a box: not a picture or video that is shown anyway (a direct link, or the
    page of a GIF that was found) and not a link to Discord."""
    if registered_domain(host_of(url) or "") in _DISCORD_SITES:
        return False
    if url in message.link_media or media_extension(url) is not None:
        return False
    return not (message.link_media and is_gif_page(url))


def _by_address(url: str) -> LinkCard:
    """A link whose page could not be read: its address is its title (a video of YouTube has its picture nevertheless)."""
    video: str | None = youtube_id(url)
    picture: str | None = None if video is None else youtube_thumbnail(video)
    return LinkCard(url, url.split("://", 1)[1].rstrip("/"), site_kind(url), picture)


def _link_box(card: LinkCard, room: int) -> Container[LayoutView]:
    """A link the way Discord previews it, in `room` characters: the site, who wrote it, the title as a link, what the page
    says about itself and its picture - large below the text for a video, else small beside it."""
    look: LinkLook = card.look or LinkLook(title=card.title, picture=card.image_url)
    lines: list[str] = []
    if look.site:
        lines.append(f"-# {fit_title(look.site, LINK_TITLE_MAX_CHARS)}")
    if look.author and look.title:
        lines.append(f"**{fit_title(look.author, LINK_TITLE_MAX_CHARS)}**")
    heading: LinkCard = replace(card, title=look.title or look.author or card.title)
    lines.append(f"**{link_line(heading, room - len('\n'.join(lines)) - len('\n****'))}**")
    description: str = _page_text(look.description, min(LINK_DESCRIPTION_MAX_CHARS, room - len("\n".join(lines)) - 1))
    text: TextDisplay[LayoutView] = TextDisplay("\n".join(present((*lines, description if len(description) > 1 else None))))

    box: Container[LayoutView] = Container(accent_colour=LINK_CARD_COLOUR if look.colour is None else look.colour)
    picture: str | None = look.picture or card.image_url
    if picture is None:
        box.add_item(text)
    elif look.large or card.kind in BIG_PICTURE_KINDS:
        box.add_item(text)
        box.add_item(MediaGallery(MediaGalleryItem(picture)))
    else:
        box.add_item(Section(text, accessory=Thumbnail(picture)))
    return box


def _invite_box(card: InviteCard, language: SupportedLanguage) -> Container[LayoutView]:
    """An invite much as Discord shows it: the picture of the server, small, beside its name, how many are online and
    members and since when it is there, and the button to join. (Banner and description of the server are left out.)"""
    lines: list[str] = [f"**{fit_title(card.name, LINK_TITLE_MAX_CHARS)}**"]
    counts: list[str] = []
    if card.online is not None:
        online: str = format_number(language, card.online)
        counts.append(translate(language, "global_chat.message.invite_card.online", online=online))
    if card.members is not None:
        members: str = format_number(language, card.members)
        counts.append(translate(language, "global_chat.message.invite_card.members", members=members))
    if counts:
        lines.append(" · ".join(counts))
    if card.created is not None:
        lines.append(f"-# {translate(language, 'global_chat.message.invite_card.created', timestamp=card.created)}")

    box: Container[LayoutView] = Container()
    top: TextDisplay[LayoutView] = TextDisplay("\n".join(lines))
    box.add_item(top if card.icon_url is None else Section(top, accessory=SizedThumbnail(card.icon_url)))
    join: str = translate(language, "global_chat.message.invite_card.join")
    box.add_item(ActionRow(Button(label=join, url=card.url)))
    return box
