from discord import Colour, Embed
from discord.utils import escape_markdown

from core.discord_api.limits import MAX_EMBED_DESCRIPTION, MAX_EMBED_FIELD_VALUE, MAX_EMBED_GLOBAL_TEXT
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import neutralise_mentions, present, shorten
from features.global_chat.config import (
    EMBED_GALLERY_MAX,
    MESSAGE_EMBED_COLOUR,
    RANK_ICON_URL,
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
    invite_stats,
    is_picture,
    link_line,
    media_references,
    reply_field,
    server_description,
    server_footer,
    share_header,
    shared_cards,
)
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard

LINKS_FIELD_NAME: str = "\u2800\u2800"
"""A field needs a name: two characters that are drawn as nothing make the gap above the links."""


def link_blocks(cards: list[LinkCard | InviteCard], language: SupportedLanguage, room: int) -> list[str]:
    """What is said about the links and invites of a message, one block each, in `room` characters together: what was
    shared and below it the title of the page or the name of the server, as a link - beside the name of a server how big
    it is."""
    if not cards:
        return []

    each: int = (room - 2 * len(cards)) // len(cards)  # (every block follows a blank line)
    blocks: list[str] = []
    for card in cards:
        stats: str = ""
        if isinstance(card, InviteCard) and (numbers := invite_stats(card, language)):
            stats = f" {numbers}"
        header: str = share_header(card, language)
        space: int = each - len(header) - 1 - len(stats)  # (the line break behind the header, the numbers behind the name)
        blocks.append(f"{header}\n{link_line(card, space)}{stats}")
    return blocks


def render_classic(message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The classic design: the message of a user as an embed - the name of the user is the title (it links to the profile),
    the avatar (with the online status on it, if there is one) sits beside it, above it is the rank of the user, the footer
    tells the server the message comes from, and below the text are the links and server invites that were shared, the link
    to join the server and who sent the message. Pictures are shown inside the embed (up to `EMBED_GALLERY_MAX`).

    The webhook keeps its own name and picture; everybody sees the same message, only the texts around it follow the
    language of the server that receives it.
    """
    profile: str = PROFILE_URL.format(user_id=message.author.user_id)
    main: Embed = Embed(
        title=translate(
            language, "global_chat.message.title", name=escape_markdown(neutralise_mentions(message.author.name))
        ),
        url=profile,
        colour=Colour(MESSAGE_EMBED_COLOUR),
    )
    avatar: str | None = avatar_reference(message)
    if avatar:
        main.set_thumbnail(url=avatar)
    origin = message.origin
    if origin is not None:
        footer: str = f"{server_footer(origin, language)}\n{server_description(language)}"
        main.set_footer(text=footer, icon_url=origin.icon_url)

    links: list[str] = []
    if message.invite_url:
        links.append(translate(language, "global_chat.message.links.server", url=message.invite_url))
    account: str = neutralise_mentions((message.author.username or message.author.name).replace("`", "'"))
    sent_by: str = translate(language, "global_chat.message.sent_by", username=account)
    value: str = "\n".join([" ".join(links), sent_by] if links else [sent_by])
    shared: list[LinkCard | InviteCard] = shared_cards(message)
    if message.reply is not None:
        reply_title, reply_value = reply_field(message.reply, language)
        main.add_field(name=reply_title, value=reply_value, inline=False)
    # what was shared comes first, a blank line above the links; a field has one value only, so the blocks share what is left
    blocks: list[str] = link_blocks(shared, language, MAX_EMBED_FIELD_VALUE - len(value))
    main.add_field(name=LINKS_FIELD_NAME, value="\n\n".join([*blocks, value]), inline=False)

    # TODO(rank system): there is none yet, so every user gets the same placeholder rank and level (see `config`).
    main.set_author(
        name=translate(language, "global_chat.message.rank", rank=RANK_PLACEHOLDER_NAME, level=RANK_PLACEHOLDER_LEVEL),
        icon_url=RANK_ICON_URL,
    )

    # Pictures go into the embed; embeds that share the address of the first one are drawn by Discord as one gallery.
    thumbnails: list[str] = present(card.image_url for card in shared if isinstance(card, LinkCard))  # (a banner)
    references: list[str] = [*media_references(message), *thumbnails]
    pictures: list[str] = [reference for reference in references if is_picture(reference)][:EMBED_GALLERY_MAX]
    if pictures:
        main.set_image(url=pictures[0])
    embeds: list[Embed] = [main]
    embeds.extend(Embed(url=profile).set_image(url=picture) for picture in pictures[1:])

    # The text takes what is left of the 6000 characters a message may carry in all its embeds.
    room: int = min(MAX_EMBED_DESCRIPTION, MAX_EMBED_GLOBAL_TEXT - sum(len(embed) for embed in embeds))
    parts: list[str] = []
    if message.content:
        parts.append(shorten(message.content, max(room - len(BLANK_LINE) - 1, 1)))
    elif references:
        parts.append(attachment_note(references, language))
    if message.reply is not None and parts:
        parts.append(
            BLANK_LINE
        )  # (the field of the answer has no blank line above it of its own, as the field of the links)
    main.description = "\n".join(parts) or None

    return OutgoingMessage(
        embeds=tuple(embeds),
        files=files_to_upload(message),
        design=MessageDesign.CLASSIC,
        status_avatar=has_status_avatar(message),
    )
