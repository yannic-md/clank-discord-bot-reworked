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
    is_picture,
    link_blocks,
    media_references,
    reply_field,
    reply_line,
    sender_line,
    server_description,
    server_footer,
    shared_cards,
)
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard

LINKS_FIELD_NAME: str = "\u2800\u2800"
"""A field needs a name: two characters that are drawn as nothing make the gap above the links."""


def _with_pictures(main: Embed, references: list[str], profile: str) -> list[Embed]:
    """`main` with the pictures among `references` inside: embeds that share its address (`profile`) are drawn by Discord
    as one gallery."""
    pictures: list[str] = [reference for reference in references if is_picture(reference)][:EMBED_GALLERY_MAX]
    if pictures:
        main.set_image(url=pictures[0])
    embeds: list[Embed] = [main]
    embeds.extend(Embed(url=profile).set_image(url=picture) for picture in pictures[1:])
    return embeds


def _room_for_text(embeds: list[Embed]) -> int:
    """What the text of the first embed can take: what is left of the 6000 characters a message may carry in all embeds."""
    return min(MAX_EMBED_DESCRIPTION, MAX_EMBED_GLOBAL_TEXT - sum(len(embed) for embed in embeds))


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
    sent_by: str = sender_line(message, language)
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

    thumbnails: list[str] = present(card.image_url for card in shared if isinstance(card, LinkCard))  # (a banner)
    references: list[str] = [*media_references(message), *thumbnails]
    embeds: list[Embed] = _with_pictures(main, references, profile)

    room: int = _room_for_text(embeds)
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


def render_classic_compact(message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The compact classic design: the author line of the embed holds the small avatar (with the online status on it, if
    there is one), the name and the level of the author (it links to the profile); the text holds whom they answer, the
    message, a line per shared link or invite and, in one line, the link to join the server and who sent the message - a
    blank line between these parts. The footer tells the server, without what it is about."""
    profile: str = PROFILE_URL.format(user_id=message.author.user_id)
    main: Embed = Embed(url=profile, colour=Colour(MESSAGE_EMBED_COLOUR))
    # TODO(rank system): there is none yet, so every user gets the same placeholder level (see `config`).
    author: str = translate(
        language,
        "global_chat.message.author_compact",
        name=neutralise_mentions(message.author.name),
        level=RANK_PLACEHOLDER_LEVEL,
    )
    main.set_author(name=author, url=profile, icon_url=avatar_reference(message))
    origin = message.origin
    if origin is not None:
        main.set_footer(text=server_footer(origin, language), icon_url=origin.icon_url)

    references: list[str] = media_references(message)
    embeds: list[Embed] = _with_pictures(main, references, profile)
    reply: str = reply_line(message.reply, language) if message.reply is not None else ""
    links: str = "\n".join(link_blocks(shared_cards(message), language, MAX_EMBED_FIELD_VALUE, between=" "))
    closing: str = sender_line(message, language)
    if message.invite_url:
        join: str = translate(language, "global_chat.message.links.server", url=message.invite_url)
        closing = f"-# {join} · {sender_line(message, language, beside=True)}"

    content: str = message.content
    if content:
        room: int = _room_for_text(embeds) - len(reply) - len(links) - len(closing) - len("\n\n" * 3)
        content = shorten(content, max(room, 1))
    elif references:
        content = attachment_note(references, language)
    main.description = "\n\n".join(present((reply, content, links, closing)))

    return OutgoingMessage(
        embeds=tuple(embeds),
        files=files_to_upload(message, as_icon=True),
        design=MessageDesign.CLASSIC_COMPACT,
        status_avatar=has_status_avatar(message),
    )
