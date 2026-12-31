import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from logging import Logger
from typing import Any

from discord import Embed
from discord.ui import Container, Item, LayoutView, MediaGallery, Section, TextDisplay, Thumbnail
from discord.utils import escape_markdown

from core.discord_api.limits import (
    MAX_EMBED_AUTHOR_NAME,
    MAX_EMBED_COUNT,
    MAX_EMBED_DESCRIPTION,
    MAX_EMBED_FIELD_NAME,
    MAX_EMBED_FIELD_VALUE,
    MAX_EMBED_FOOTER_TEXT,
    MAX_EMBED_GLOBAL_TEXT,
    MAX_EMBED_TITLE,
    MAX_MESSAGE_CONTENT,
    MAX_V2_MEDIA_GALLERY_ITEMS,
    MAX_V2_TOTAL_COMPONENTS,
    MAX_V2_TOTAL_MEDIA_ITEMS,
    MAX_V2_TOTAL_TEXT_LENGTH,
)
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.permissions import bot_invite_url
from features.global_chat.common.sanitize import neutralise_mentions, present, shorten
from features.global_chat.config import (
    CUSTOM_LINKS_MAX_CHARS,
    CUSTOM_LINKS_MIN_CHARS,
    CUSTOM_MIN_MESSAGE_CHARS,
    EMBED_GALLERY_MAX,
    MESSAGE_AVATAR_SIZE,
    MESSAGE_THUMBNAIL_SIZE,
)
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.container import above_the_line
from features.global_chat.designs.custom.variables import (
    ONCE_VARIABLES,
    PROFILE_STAND_IN,
    fill,
    picture_name,
    used_variables,
)
from features.global_chat.designs.shared import (
    BIG_PICTURE_KINDS,
    BLANK_LINE,
    PROFILE_URL,
    SizedThumbnail,
    attachment_note,
    avatar_reference,
    description_line,
    has_status_avatar,
    is_picture,
    is_spoiler,
    link_blocks,
    media_references,
    plain_title,
    profile_url,
    reply_field,
    sender_line,
    server_footer,
    server_label,
    server_name,
    shared_cards,
    with_level_up,
    with_pictures,
)
from features.global_chat.levels.ranks import rank_name_of, rank_of
from features.global_chat.message_flow.model import ChatMessage, LinkCard
from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.util.render import build_item
from features.misc.builder.formatting import format_number
from features.misc.builder.interactive.draft import InteractiveLibrary
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.interactive.outgoing.payload import template_nodes

logger: Logger = logging.getLogger("discord")

NO_VALUE: str = "—"
"""What stands for a number that is not known."""
_MEDIA: str = "{media}"
_REPLY_HALVES: frozenset[str] = frozenset({"reply.title", "reply.text"})
_REPLY_PLACES: frozenset[str] = _REPLY_HALVES | {"reply"}
_NAMES: frozenset[str] = frozenset({"user.name", "user.username", "user.rank", "server.name", "bot.name"})
"""The placeholders for names that others chose: where an embed formats them, they are escaped."""
# the address of the author's profile as a template writes it, and a link to it
_PROFILE_ADDRESS: str = r"https://discord(?:app)?\.com/users/\{user\.id}"
_LINK_WORDS: str = r"\[((?:[^\[\]]|\[[^\[\]]*])*)]"  # (the words may hold brackets of their own)
_PROFILE_LINK: re.Pattern[str] = re.compile(_LINK_WORDS + r"\(<?(?:\{user\.profile}|" + _PROFILE_ADDRESS + r")>?\)")
# (the placeholder alone becomes empty when it is filled in - between angle brackets it would leave those behind)
_BARE_PROFILE: re.Pattern[str] = re.compile(r"<\{user\.profile}>|<?" + _PROFILE_ADDRESS + ">?")

type ValueOf = Callable[[str], str | None]


class DesignTooLong(Exception):
    """The texts of the template and of a message together are more than Discord takes."""


class DesignTooMany(Exception):
    """The template and what a message carries are more components (or embeds) than Discord takes."""


class DesignEmpty(Exception):
    """Nothing of the template can be shown."""


def render_custom(message: ChatMessage, language: SupportedLanguage, template: CustomTemplate) -> OutgoingMessage | None:
    """The message in the template of a server, or `None` if it cannot be shown in it (any more): then the server is sent
    another design."""
    # noinspection PyBroadException
    try:
        return compose_custom(message, language, template)
    except DesignTooLong, DesignTooMany, DesignEmpty:
        logger.warning("global-chat: message %s does not fit a custom design", message.message_id, exc_info=True)
    except Exception:  # whatever a hand-edited or old template breaks on: the message has to arrive
        logger.exception("global-chat: a custom design could not be rendered")
    return None


def compose_custom(message: ChatMessage, language: SupportedLanguage, template: CustomTemplate) -> OutgoingMessage:
    """`render_custom`, which says why a message cannot be shown.

    Raises:
        DesignTooLong: If the texts are longer than Discord takes.
        DesignTooMany: If there are more components or embeds than Discord takes.
        DesignEmpty: If nothing is left to show.
    """
    if template.kind is PayloadKind.EMBED:
        return _embed_message(message, language, template)
    return _container_message(message, language, template)


#
#                                       WHAT A PLACEHOLDER STANDS FOR
#


def _value(name: str, message: ChatMessage, language: SupportedLanguage, *, plain: bool) -> str | None:
    """What a placeholder stands for in `message` - `None` if it is none. `plain` is for places that Discord shows as they
    are written (the title, footer and author of an embed, the name of a field)."""
    author = message.author
    origin = message.origin
    shown: str = neutralise_mentions(author.name)
    account: str = neutralise_mentions(author.username or author.name)
    match name:
        case "user" | "user.mention":
            if plain:
                return f"@{shown}"
            # (a mention shows the Discord name and leads to the profile: not for a nickname or a switched off link)
            if author.nicknamed or not author.profile_link:
                return f"@{plain_title(shown)}"
            return f"<@{author.user_id}>"
        case "user.name":
            return shown if plain else plain_title(shown)
        case "user.username":
            return account if plain else plain_title(account)
        case "user.id":
            return str(author.user_id)
        case "user.profile":
            return profile_url(message) or ""
        case "reply.title" | "reply.text":
            if message.reply is None:
                return ""
            title, quote = reply_field(message.reply, language)
            return title if name == "reply.title" else quote
        case "user.rank":
            called: str = rank_name_of(author.level, author.rank_name, language)
            return called if plain else plain_title(called)
        case "user.rank_emoji":
            return rank_of(author.level).emoji
        case "user.level":
            return with_level_up(str(author.level), message, language)
        case "server" | "server.invite":
            return message.invite_url or ""
        case "server.join":
            if not message.invite_url:
                return ""
            if plain:
                return f"{translate(language, 'global_chat.message.join')}: {message.invite_url}"
            return translate(language, "global_chat.message.links.server", url=f"<{message.invite_url}>")
        case "server.name":
            if origin is None:
                return ""
            return server_name(origin) if plain else server_label(origin)
        case "server.stats":
            if origin is None:
                return ""
            stats: str = server_footer(origin, language, name="", section="server_line").strip()
            return stats.replace("`", "") if plain else stats
        case "server.description":
            return "" if origin is None else description_line(origin, language) or ""
        case "server.members" | "server.online" | "server.bots":
            if origin is None:
                return ""
            numbers: dict[str, int | None] = {
                "server.members": origin.member_count,
                "server.online": origin.online_count,
                "server.bots": origin.bot_count,
            }
            number: int | None = numbers[name]
            return NO_VALUE if number is None else format_number(language, number)
        case "sent_by":
            line: str = sender_line(message, language, beside=True)
            return line.replace("`", "") if plain else line
        case "bot" | "bot.invite":
            return "" if message.bot is None else bot_invite_url(message.bot.user_id)
        case "bot.name":
            if message.bot is None:
                return ""
            return message.bot.name if plain else plain_title(message.bot.name)
        case _:
            return None


def _values(message: ChatMessage, language: SupportedLanguage, blocks: dict[str, str], *, plain: bool = False) -> ValueOf:
    """The values of all placeholders; `blocks` are those of the parts of the message (`message`, `reply`, `links`)."""

    def value_of(name: str) -> str | None:
        if name in blocks:
            return blocks[name]
        return _value(name, message, language, plain=plain)

    return value_of


def _without_profile_links(text: str) -> str:
    """A text of a template without its links to the profile of the author (they switched that off): the words of a link
    stay."""
    return _BARE_PROFILE.sub("", _PROFILE_LINK.sub(r"\1", text))


def _reply_block(message: ChatMessage, language: SupportedLanguage) -> str:
    """Whom the message answers and a quote of what it answers - empty if it answers nothing."""
    if message.reply is None:
        return ""
    return "\n".join(reply_field(message.reply, language, bold=True))


def _links_block(message: ChatMessage, language: SupportedLanguage, room: int, cap: int = CUSTOM_LINKS_MAX_CHARS) -> str:
    """The links and invites of the message in at most `room` characters - empty if there are none or there is no room."""
    cards = shared_cards(message)
    room = min(room, cap)
    if not cards or room < CUSTOM_LINKS_MIN_CHARS:
        return ""
    return shorten("\n\n".join(link_blocks(cards, language, room)), room)


def _added_by_message(text: str, value_of: ValueOf) -> int:
    """The characters that stand in `text` only once it has the text of the message, besides that text itself: the line
    break of a line that holds nothing else."""
    shown: str = fill(text, lambda name: "x" if name == "message" else value_of(name))
    return len(shown) - len(fill(text, value_of)) - text.count("{message}")


def _references(message: ChatMessage, *, every_page: bool = False) -> list[str]:
    """What the message carries to be looked at: its pictures and videos, and the picture of a shared video - with
    `every_page`, as the embed designs do it, the picture of every shared page."""
    links: list[LinkCard] = [card for card in shared_cards(message) if isinstance(card, LinkCard)]
    thumbnails: list[str] = present(link.image_url for link in links if every_page or link.kind in BIG_PICTURE_KINDS)
    return [*media_references(message), *thumbnails]


def _message_block(message: ChatMessage, references: list[str], language: SupportedLanguage, room: int) -> str:
    """The text of the message (or what says that it has none but something to look at) in at most `room` characters."""
    content: str = message.content
    if not content and references:
        content = attachment_note(references, language)
    return shorten(content, max(room, 1)) if content else ""


@dataclass
class _Pictures:
    """Replaces the picture placeholders of a template and notes where the drawn picture of the author went."""

    message: ChatMessage
    large: bool = False
    """The drawn picture is shown as a picture."""
    icon: bool = False
    """The drawn picture is shown as a small round icon (of an author or a footer)."""
    sizes: dict[int, int] = field(default_factory=dict)
    """The sizes of the pictures beside a text, by the component they belong to: those of the built-in designs."""

    def address(self, address: str | None, *, as_icon: bool = False) -> str | None:
        """What stands at `address` in the message: the address itself, the picture of a placeholder, or nothing."""
        name: str | None = picture_name(address)
        if name is None:
            return address
        if name == "server.icon":
            return None if self.message.origin is None else self.message.origin.icon_url
        if name == "user.rank_icon":
            return rank_of(self.message.author.level).icon_url
        if name == "user.avatar_original" or not has_status_avatar(self.message):
            return self.message.author.avatar_url
        if as_icon:
            self.icon = True
        else:
            self.large = True
        return avatar_reference(self.message)

    def files(self) -> tuple[OutgoingFile, ...]:
        """What is uploaded with the message: its files and - if the template shows it - the drawn picture, in the shape
        that suits the place it is in."""
        message = self.message
        picture: OutgoingFile | None = None
        if self.large:
            picture = message.avatar_file
        elif self.icon:
            picture = message.avatar_icon_file or message.avatar_file
        return message.files if picture is None else (*message.files, picture)

    @property
    def drawn(self) -> bool:
        """Whether the message carries the drawn picture."""
        return self.large or self.icon


#
#                                       CONTAINERS
#


def _text_nodes(nodes: list[ComponentNode]) -> list[ComponentNode]:
    """Every text display, also those inside containers."""
    found: list[ComponentNode] = []
    for node in nodes:
        if node.kind is ComponentKind.TEXT_DISPLAY:
            found.append(node)
        elif node.kind is ComponentKind.CONTAINER:
            found.extend(_text_nodes(node.children))
    return found


def _galleries(references: list[str], new_id: Callable[[], int]) -> list[ComponentNode]:
    """The pictures and videos of a message as galleries."""
    galleries: list[ComponentNode] = []
    for start in range(0, len(references), MAX_V2_MEDIA_GALLERY_ITEMS):
        items = references[start : start + MAX_V2_MEDIA_GALLERY_ITEMS]
        galleries.append(
            ComponentNode(
                id=new_id(),
                kind=ComponentKind.MEDIA_GALLERY,
                gallery_items=[GalleryItem(media_url=item, spoiler=is_spoiler(item)) for item in items],
            )
        )
    return galleries


def _closing_places(node: ComponentNode) -> tuple[list[str], str] | None:
    """The places and the last line of `node`, if it is the block the container design has below the media: `{reply}`,
    `{links}` or both in lines of their own and then the line with `{sent_by}`."""
    if node.kind is not ComponentKind.TEXT_DISPLAY or node.has_accessory:
        return None

    lines: list[str] = [line.strip() for line in node.content.split("\n") if line.strip()]
    if lines[:-1] not in (["{reply}"], ["{links}"], ["{reply}", "{links}"]):
        return None
    names: set[str] = set(used_variables(lines[-1]))
    if "sent_by" not in names or names.intersection(ONCE_VARIABLES):
        return None
    return [line[1:-1] for line in lines[:-1]], lines[-1]


@dataclass(frozen=True, slots=True)
class _Closing:
    """The block below the media, laid out as the container design does it."""

    nodes: list[ComponentNode]
    shared: bool
    """Whether it shows what was answered or shared - else the space in front of it goes."""
    links: bool
    """Whether the links of the message have their place in it."""


def _node_of(part: Section[LayoutView] | TextDisplay | MediaGallery, new_id: Callable[[], int]) -> ComponentNode:
    """A part of the container design as a component of a template."""
    if isinstance(part, MediaGallery):
        items = [GalleryItem(media_url=item.media.url) for item in part.items]
        return ComponentNode(id=new_id(), kind=ComponentKind.MEDIA_GALLERY, gallery_items=items)
    if isinstance(part, Section):
        text, picture = part.children[0], part.accessory
        assert isinstance(text, TextDisplay) and isinstance(picture, Thumbnail)
        return ComponentNode(
            id=new_id(), kind=ComponentKind.TEXT_DISPLAY, content=text.content, thumbnail_url=picture.media.url
        )
    return ComponentNode(id=new_id(), kind=ComponentKind.TEXT_DISPLAY, content=part.content)


def _closing(
    message: ChatMessage,
    language: SupportedLanguage,
    places: list[str],
    sent: str,
    room: int,
    new_id: Callable[[], int],
) -> _Closing:
    """The block with whom the message answers, its links and invites (in `room` characters) and `sent`."""
    reply: str = _reply_block(message, language) if "reply" in places else ""
    cards = shared_cards(message) if "links" in places and room >= CUSTOM_LINKS_MIN_CHARS else []
    each: int = (room - 2 * len(cards)) // max(len(cards), 1)
    parts = above_the_line(reply or None, cards, sent, language, each)
    return _Closing([_node_of(part, new_id) for part in parts], bool(reply or cards), "links" in places)


def _without_loose_separators(nodes: list[ComponentNode]) -> list[ComponentNode]:
    """`nodes` without separators that separate nothing any more: at the start, at the end and behind another one."""
    kept: list[ComponentNode] = []
    for node in nodes:
        if node.kind is ComponentKind.SEPARATOR and (not kept or kept[-1].kind is ComponentKind.SEPARATOR):
            continue
        kept.append(node)
    while kept and kept[-1].kind is ComponentKind.SEPARATOR:
        kept.pop()
    return kept


def _filled_nodes(
    nodes: list[ComponentNode],
    value_of: ValueOf,
    pictures: _Pictures,
    references: list[str],
    closings: dict[int, _Closing],
    new_id: Callable[[], int],
) -> list[ComponentNode]:
    """The components with their placeholders filled in; what has nothing left to show is left out. `closings` are the
    blocks below the media, by the component of the template they stand for."""
    filled: list[ComponentNode] = []
    removed: bool = False
    for index, node in enumerate(nodes):
        closing: _Closing | None = closings.get(node.id)
        after: _Closing | None = closings.get(nodes[index + 1].id) if index + 1 < len(nodes) else None
        if closing is not None:
            filled.extend(closing.nodes)
            for part in closing.nodes:
                if part.thumbnail_url:
                    pictures.sizes[part.id] = MESSAGE_THUMBNAIL_SIZE
        elif node.kind is ComponentKind.SEPARATOR and not node.visible and after is not None and not after.shared:
            removed = True  # (the space in front of what was shared goes with it)
        elif node.kind is ComponentKind.TEXT_DISPLAY:
            first, *others = [fill(part, value_of) for part in node.content.split(_MEDIA)]
            thumbnail: str | None = pictures.address(node.thumbnail_url)
            head: ComponentNode = replace(node, content=first, thumbnail_url=thumbnail)
            placeholder: str | None = picture_name(node.thumbnail_url)
            if placeholder is not None:
                pictures.sizes[head.id] = MESSAGE_THUMBNAIL_SIZE if placeholder == "server.icon" else MESSAGE_AVATAR_SIZE
            if first.strip() or head.has_accessory:
                filled.append(head if first.strip() else replace(head, content=BLANK_LINE))
            else:
                removed = True
            for text in others:
                filled.extend(_galleries(references, new_id))
                if text.strip():
                    filled.append(ComponentNode(id=new_id(), kind=ComponentKind.TEXT_DISPLAY, content=text))
        elif node.kind is ComponentKind.CONTAINER:
            children = _filled_nodes(node.children, value_of, pictures, references, closings, new_id)
            if children:
                filled.append(replace(node, children=children))
            else:
                removed = True
        elif node.kind is ComponentKind.MEDIA_GALLERY:
            items: list[GalleryItem] = []
            for item in node.gallery_items:
                address: str | None = pictures.address(item.media_url)
                if address:
                    items.append(replace(item, media_url=address))
            if items:
                filled.append(replace(node, gallery_items=items))
            else:
                removed = True
        else:
            filled.append(node)
    return _without_loose_separators(filled) if removed else filled


def _container_message(message: ChatMessage, language: SupportedLanguage, template: CustomTemplate) -> OutgoingMessage:
    """A message in a template of the container builder."""
    nodes, library = template_nodes(template.data)
    if not nodes:
        raise DesignEmpty
    if not message.author.profile_link:
        for node in _walk(nodes):
            node.content = _without_profile_links(node.content)

    counter: list[int] = [max((node.id for node in _walk(nodes)), default=0)]

    def new_id() -> int:
        counter[0] += 1
        return counter[0]

    reply: str = _reply_block(message, language)
    texts: list[ComponentNode] = _text_nodes(nodes)
    placed: set[str] = {name for node in texts for name in used_variables(node.content)}
    if placed & _REPLY_PLACES:
        placed.add("reply")

    # what the texts of the template take without the text and the links of the message tells what is left for those
    empty: ValueOf = _values(message, language, {"message": "", "links": "", "media": "", "reply": reply})
    taken: int = sum(len(fill(node.content, empty)) for node in texts) + (0 if "reply" in placed else len(reply))
    left: int = MAX_V2_TOTAL_TEXT_LENGTH - taken
    spare: int = left - min(len(message.content), CUSTOM_MIN_MESSAGE_CHARS)

    closings: dict[int, _Closing] = {}
    for node in texts:
        found = _closing_places(node)
        if found is not None:
            closings[node.id] = _closing(message, language, found[0], fill(found[1], empty), spare, new_id)
            left -= sum(len(part.content) for part in closings[node.id].nodes) - len(fill(node.content, empty))

    laid_out: bool = any(closing.links for closing in closings.values())  # (with the pictures of what was shared)
    links: str = "" if laid_out else _links_block(message, language, spare)
    references: list[str] = media_references(message) if laid_out else _references(message)
    # (as much of the message as the built-in designs show)
    left -= sum(_added_by_message(node.content, empty) for node in texts)
    room: int = min(left - len(links), MAX_V2_TOTAL_TEXT_LENGTH // 2)
    said: str = _message_block(message, references, language, room)
    value_of: ValueOf = _values(message, language, {"message": said, "links": links, "media": "", "reply": reply})

    pictures: _Pictures = _Pictures(message)
    shown: list[ComponentNode] = _filled_nodes(nodes, value_of, pictures, references, closings, new_id)

    # what the template has no place for stands at the bottom
    appended: list[ComponentNode] = []
    if "reply" not in placed and reply:
        appended.append(ComponentNode(id=new_id(), kind=ComponentKind.TEXT_DISPLAY, content=reply))
    if "media" not in placed:
        appended.extend(_galleries(references, new_id))
    if "links" not in placed and links:
        appended.append(ComponentNode(id=new_id(), kind=ComponentKind.TEXT_DISPLAY, content=links))
    if appended:
        last: ComponentNode | None = shown[-1] if shown and shown[-1].kind is ComponentKind.CONTAINER else None
        if last is None:
            shown.extend(appended)
        else:
            last.children = [*last.children, *appended]
    if not shown:
        raise DesignEmpty

    _check_layout(shown)  # (before anything is built: discord.py refuses what is too much with an error of its own)
    view: LayoutView = LayoutView(timeout=None)
    for node in shown:
        view.add_item(_build(node, library, pictures.sizes))

    return OutgoingMessage(
        view=view, files=pictures.files(), design=MessageDesign.CUSTOM_CONTAINER, status_avatar=pictures.drawn
    )


def _build(node: ComponentNode, library: InteractiveLibrary, sizes: dict[int, int]) -> Item:
    """`build_item`, with the sizes of the built-in designs for the pictures beside a text."""
    if node.kind is ComponentKind.CONTAINER:
        container: Container = Container(accent_colour=node.accent_colour, spoiler=node.spoiler)
        for child in node.children:
            container.add_item(_build(child, library, sizes))
        return container

    size: int | None = sizes.get(node.id)
    if size is None or not node.thumbnail_url:
        return build_item(node, library, final=True)
    # TODO(discord.py): discord.py does not officially support the `size` of a thumbnail yet, so it is set by hand here (see
    #  `SizedThumbnail` in `shared`) and a template cannot choose it: every picture has the size it has in the container
    #  design. Once discord.py supports it, adjust the thumbnail sizes: hand them to `Thumbnail` the official way and let the
    #  builder offer them.
    picture: SizedThumbnail = SizedThumbnail(node.thumbnail_url, picture_size=size)
    picture.description, picture.spoiler = node.thumbnail_description, node.thumbnail_spoiler
    return Section(TextDisplay(node.content), accessory=picture)


def _walk(nodes: list[ComponentNode]) -> list[ComponentNode]:
    """Every component, also those inside containers."""
    found: list[ComponentNode] = []
    for node in nodes:
        found.append(node)
        found.extend(_walk(node.children))
    return found


def _check_layout(nodes: list[ComponentNode]) -> None:
    """Whether Discord takes the components: how many there are, how much text and how many pictures."""
    every: list[ComponentNode] = _walk(nodes)
    # (a thumbnail or button beside a text is a component of its own, and so is the section that holds both)
    count: int = len(every) + sum(2 for node in every if node.has_accessory) + sum(len(node.item_ids) for node in every)
    if count > MAX_V2_TOTAL_COMPONENTS:
        raise DesignTooMany
    if sum(len(node.content) for node in every) > MAX_V2_TOTAL_TEXT_LENGTH:
        raise DesignTooLong
    media: int = sum(len(node.gallery_items) + int(node.has_thumbnail) for node in every)
    if media > MAX_V2_TOTAL_MEDIA_ITEMS:
        raise DesignTooMany


#
#                                       EMBEDS
#


@dataclass(frozen=True, slots=True)
class EmbedSlot:
    """A text of a stored embed (or of the message above the embeds)."""

    owner: dict[str, Any]
    key: str
    limit: int
    plain: bool = False
    """Discord shows it as it is written."""
    embed: int | None = None
    """Which embed it belongs to; `None` for the message above them."""
    marked: bool = False
    """Discord formats it (but follows no link and no mention in it): the names in it are escaped."""

    @property
    def text(self) -> str:
        return str(self.owner[self.key])


def embed_slots(entries: list[dict[str, Any]]) -> list[EmbedSlot]:
    """The texts of the stored embeds."""
    slots: list[EmbedSlot] = []

    def add(owner: object, key: str, limit: int, index: int, *, plain: bool = False, marked: bool = False) -> None:
        if isinstance(owner, dict) and isinstance(owner.get(key), str) and owner[key]:
            slots.append(EmbedSlot(owner, key, limit, plain, index, marked))

    for number, entry in enumerate(entries):
        add(entry, "title", MAX_EMBED_TITLE, number, plain=True, marked=True)
        add(entry, "description", MAX_EMBED_DESCRIPTION, number)
        for embed_field in entry.get("fields") or []:
            add(embed_field, "name", MAX_EMBED_FIELD_NAME, number, plain=True, marked=True)
            add(embed_field, "value", MAX_EMBED_FIELD_VALUE, number)
        add(entry.get("footer"), "text", MAX_EMBED_FOOTER_TEXT, number, plain=True)
        add(entry.get("author"), "name", MAX_EMBED_AUTHOR_NAME, number, plain=True)
    return slots


def _embed_pictures(entry: dict[str, Any], pictures: _Pictures) -> None:
    """Put the pictures of the placeholders into a stored embed; a place without a picture goes."""
    for part, key, as_icon in (
        ("thumbnail", "url", False),
        ("image", "url", False),
        ("author", "icon_url", True),
        ("footer", "icon_url", True),
    ):
        owner = entry.get(part)
        if not isinstance(owner, dict) or not owner.get(key):
            continue
        address: str | None = pictures.address(str(owner[key]), as_icon=as_icon)
        if address:
            owner[key] = address
            owner.pop("proxy_url" if key == "url" else "proxy_icon_url", None)
        elif key == "url":
            entry.pop(part)
        else:
            owner.pop(key)


def _embed_links(entry: dict[str, Any], value_of: ValueOf, forbidden: str | None) -> None:
    """Fill the addresses the title and the author of a stored embed link to; a link without one goes, and so does one to
    `forbidden` (the profile of an author who does not want it linked)."""
    for owner in (entry, entry.get("author")):
        if not isinstance(owner, dict) or not owner.get("url"):
            continue
        written: str = str(owner["url"])
        address: str = fill("{user.profile}" if written == PROFILE_STAND_IN else written, value_of)
        if address and address != forbidden:
            owner["url"] = address
        else:
            owner.pop("url")


def _drop_empty(entry: dict[str, Any]) -> bool:
    """Take the parts of a filled embed out that have nothing left; `False` if nothing at all is left."""
    for key in ("title", "description"):
        if not str(entry.get(key) or "").strip():
            entry.pop(key, None)

    fields = [item for item in entry.get("fields") or [] if str(item.get("value") or "").strip()]
    for item in fields:
        if not str(item.get("name") or "").strip():
            item["name"] = BLANK_LINE
    entry["fields"] = fields

    for part, key in (("footer", "text"), ("author", "name")):
        owner = entry.get(part)
        if isinstance(owner, dict) and not str(owner.get(key) or "").strip():
            entry.pop(part)

    return any(entry.get(key) for key in ("title", "description", "fields", "footer", "author", "thumbnail", "image"))


def _embed_message(message: ChatMessage, language: SupportedLanguage, template: CustomTemplate) -> OutgoingMessage:
    """A message in a template of the embed builder."""
    entries: list[dict[str, Any]] = [entry for entry in template.data if isinstance(entry, dict)]
    above: dict[str, Any] = {"content": template.content}
    slots: list[EmbedSlot] = embed_slots(entries)
    if template.content:
        slots.append(EmbedSlot(above, "content", MAX_MESSAGE_CONTENT))
    if not message.author.profile_link:
        for place in slots:
            place.owner[place.key] = _without_profile_links(place.text)

    references: list[str] = _references(message, every_page=True)
    reply: str = _reply_block(message, language)
    placed: set[str] = {name for slot in slots for name in used_variables(slot.text)}
    if placed & _REPLY_PLACES:
        placed.add("reply")
    media_embed: int | None = next((slot.embed for slot in slots if _MEDIA in slot.text), None)
    # (the embeds that answer in a field: as in the classic design, a blank line sets their text apart from it)
    quoting: set[int] = set()
    if message.reply is not None:
        for candidate in slots:
            quoted: int | None = candidate.embed
            if quoted is not None and _REPLY_HALVES.intersection(used_variables(candidate.text)):
                quoting.add(quoted)
    gap: str = f"\n{BLANK_LINE}"

    empty: dict[str, str] = {"message": "", "links": "", "media": "", "reply": reply}

    def values(slot: EmbedSlot, blocks: dict[str, str]) -> ValueOf:
        found: ValueOf = _values(message, language, blocks, plain=slot.plain)
        if not slot.marked:
            return found

        def escaped(name: str) -> str | None:
            value: str | None = found(name)
            return escape_markdown(value) if value and name in _NAMES else value

        return escaped

    def taken(slot: EmbedSlot, blocks: dict[str, str]) -> int:
        return len(fill(slot.text, values(slot, blocks)))

    def holder_of(name: str) -> EmbedSlot | None:
        return next((slot for slot in slots if f"{{{name}}}" in slot.text), None)

    def room_in(name: str, blocks: dict[str, str], reserve: int = 0) -> int:
        """What is left for the block `name` where the template has it: in its own text and, for an embed, in all of them -
        `reserve` characters are kept for the text of the message."""
        left: int = MAX_EMBED_GLOBAL_TEXT - sum(taken(slot, blocks) for slot in slots if slot.embed is not None)
        left -= len(gap) * len(quoting) + reserve
        if "reply" not in placed:
            left -= len(reply) + 2
        holder: EmbedSlot | None = holder_of(name)
        if holder is None:
            return min(left, MAX_EMBED_DESCRIPTION)
        # (the links leave room for the blank line they bring: see `link_blocks`)
        added: int = _added_by_message(holder.text, values(holder, blocks)) if name == "message" else 0
        left -= added if holder.embed is not None else 0
        own: int = holder.limit - taken(holder, blocks) - added - (len(gap) if holder.embed in quoting else 0)
        if reserve and "{message}" in holder.text:
            own -= reserve
        return own if holder.embed is None else min(left, own)

    links_room: int = room_in("links", empty, min(len(message.content), CUSTOM_MIN_MESSAGE_CHARS))
    holding: EmbedSlot | None = holder_of("links")
    # (a field holds nothing but its own text: the links may fill it, as in the classic design)
    in_field: bool = holding is not None and holding.key == "value"
    links: str = _links_block(message, language, links_room, MAX_EMBED_FIELD_VALUE if in_field else CUSTOM_LINKS_MAX_CHARS)
    said: str = _message_block(message, references, language, room_in("message", {**empty, "links": links}))
    finished: dict[str, str] = {"message": said, "links": links, "media": "", "reply": reply}

    filled: list[tuple[EmbedSlot, str]] = [(slot, fill(slot.text, values(slot, finished))) for slot in slots]
    for place, text in filled:
        if len(text) > place.limit:
            raise DesignTooLong
        place.owner[place.key] = text
    hidden: str | None = None if message.author.profile_link else PROFILE_URL.format(user_id=message.author.user_id)
    for number, entry in enumerate(entries):
        _embed_links(entry, _values(message, language, finished, plain=True), hidden)
        if number in quoting and str(entry.get("description") or "").strip():
            entry["description"] = f"{entry['description']}{gap}"

    pictures: _Pictures = _Pictures(message)
    embeds: list[Embed] = []
    media_target: Embed | None = None
    for number, entry in enumerate(entries):
        _embed_pictures(entry, pictures)
        if not _drop_empty(entry):
            continue
        embed: Embed = Embed.from_dict(entry)
        embeds.append(embed)
        if number == media_embed:
            media_target = embed

    missing: str = "\n\n".join(present((None if "reply" in placed else reply, None if "links" in placed else links)))
    if missing:
        _append_text(embeds, missing)
    shown: list[str] = [item for item in references if is_picture(item)][:EMBED_GALLERY_MAX]
    _add_pictures(embeds, media_target, shown, profile_url(message))

    content: str = str(above["content"]).strip()
    if not content and not embeds:
        raise DesignEmpty
    if len(embeds) > MAX_EMBED_COUNT:
        raise DesignTooMany
    if sum(len(embed) for embed in embeds) > MAX_EMBED_GLOBAL_TEXT:
        raise DesignTooLong

    return OutgoingMessage(
        content=content or None,
        embeds=tuple(embeds),
        files=pictures.files(),
        design=MessageDesign.CUSTOM_EMBED,
        status_avatar=pictures.drawn,
    )


def _append_text(embeds: list[Embed], text: str) -> None:
    """Put `text` at the bottom: into the text of the last embed, or an embed of its own if it does not fit there."""
    last: Embed | None = embeds[-1] if embeds else None
    if last is not None and not last.fields:
        joined: str = "\n\n".join(present((last.description, text)))
        if len(joined) <= MAX_EMBED_DESCRIPTION:
            last.description = joined
            return
    embeds.append(Embed(description=text, colour=None if last is None else last.colour))


def _add_pictures(embeds: list[Embed], target: Embed | None, pictures: list[str], profile: str | None) -> None:
    """Show the pictures of a message: in the embed the template put `{media}` in, else in the last one - or in an embed of
    their own if that one has a picture already. Several pictures make a gallery, which needs an address (`profile`, the
    author's, if the embed has none - `None` if that is not to be linked, see `with_pictures`)."""
    if not pictures:
        return

    if target is None:
        target = embeds[-1] if embeds else None
    if target is None or target.image.url:
        target = Embed(colour=None if target is None else target.colour)
        embeds.append(target)
    address: str | None = str(target.url) if target.url else profile
    if len(pictures) > 1 and address and not target.url:
        target.url = address
    position: int = next(number for number, embed in enumerate(embeds) if embed is target)
    embeds[position : position + 1] = with_pictures(target, pictures, address)
