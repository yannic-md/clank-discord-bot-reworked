import re
from urllib.parse import urlsplit

from discord import Colour, Embed
from discord.utils import escape_markdown

from core.discord_api.limits import MAX_EMBED_DESCRIPTION, MAX_EMBED_FIELD_VALUE, MAX_EMBED_GLOBAL_TEXT
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import neutralise_everyone, neutralise_mentions, present, shorten
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import (
    EMBED_FOOTER_NAME_LIMIT,
    EMBED_GALLERY_MAX,
    IMAGE_EXTENSIONS,
    LINK_MAX_CARDS,
    LINK_TITLE_MAX_CHARS,
    LINK_TITLE_MIN_CHARS,
    MESSAGE_EMBED_COLOUR,
    RANK_ICON_URL,
    RANK_PLACEHOLDER_LEVEL,
    RANK_PLACEHOLDER_NAME,
    REPLY_EXCERPT_LENGTH,
    REPLY_NAME_LIMIT,
    SPOILER_PREFIX,
    VIDEO_EXTENSIONS,
)
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard, ReplyPreview
from features.misc.builder.formatting import format_number

PROFILE_URL: str = "https://discord.com/users/{user_id}"
"""The title of a message links to the profile of the user who wrote it."""
ATTACHMENT_SCHEME: str = "attachment://"
BLANK_LINE: str = "\u2800"
"""A character that is drawn as nothing and is no space (Discord cuts those off): a line of it is a blank line that stays."""
LINKS_FIELD_NAME: str = "\u2800\u2800"
"""A field needs a name: two characters that are drawn as nothing make the gap above the links."""


def server_footer(stats: ServerStats, language: SupportedLanguage) -> str:
    """The footer that says where a message comes from: the server and how many members and bots it has (the bot count is
    left out while it is not known)."""
    name: str = neutralise_mentions(shorten(stats.name, EMBED_FOOTER_NAME_LIMIT))
    members: str = format_number(language, stats.member_count)
    if stats.bot_count is None:
        return translate(language, "global_chat.message.footer.members_only", server=name, members=members)

    bots: str = format_number(language, stats.bot_count)
    return translate(language, "global_chat.message.footer.with_bots", server=name, members=members, bots=bots)


def reply_field(reply: ReplyPreview, language: SupportedLanguage) -> tuple[str, str]:
    """The name and the value of the field that says what a message answers: whom, and a quote of the message - or that the
    message is gone. The name of the user and the quote are texts of users: nothing in them formats the field."""
    if reply.author_name is None:
        return (
            translate(language, "global_chat.message.reply.title_gone"),
            translate(language, "global_chat.message.reply.gone"),
        )

    title: str = translate(language, "global_chat.message.reply.title", name=_fit(reply.author_name, REPLY_NAME_LIMIT))
    if reply.excerpt:
        quote: str = _fit(reply.excerpt, REPLY_EXCERPT_LENGTH + 30)  # (some room for what makes the text plain)
    elif reply.placeholder:
        quote = translate(language, f"global_chat.message.placeholder.{reply.placeholder}")
    else:
        quote = "…"
    return title, translate(language, "global_chat.message.reply.excerpt", text=quote)


def _link_target(url: str) -> str:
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
    between them (so they are no strike-through or spoiler)."""
    text: str = _INVISIBLE.sub("", " ".join(title.split())).translate(_TITLE_LOOKALIKES)  # (a line break is a space first)
    text = neutralise_everyone(text)  # (after the zero width characters went: they must not take this one away again)
    text = _LONE_UNDERSCORE.sub("\uff3f", text)
    return _DOUBLE.sub("\\1\u200b", text)


def _fit(title: str, room: int) -> str:
    """The title of a page (see `plain_title`), cut with an ellipsis so that it takes at most `room` characters."""
    limit: int = max(room, 1)
    while True:
        shown: str = plain_title(shorten(" ".join(title.split()), limit))
        if len(shown) <= room or limit <= 1:
            return shown
        limit -= len(shown) - room


def invite_stats(card: InviteCard, language: SupportedLanguage) -> str:
    """How big the server of an invite is, as it stands beside its name: `(🟢10 - 👥50)` - how many are online and how many
    are on it (what is not known is left out, and so are the brackets if nothing is)."""
    parts: list[str] = []
    if card.online is not None:
        parts.append(f"`🟢{format_number(language, card.online)}`")
    if card.members is not None:
        parts.append(f"`👥{format_number(language, card.members)}`")
    return f"({' - '.join(parts)})" if parts else ""


def link_blocks(cards: list[LinkCard | InviteCard], language: SupportedLanguage, room: int) -> list[str]:
    """What is said about the links and invites of a message, one block each, in `room` characters together: what was
    shared (a link, a YouTube video, a server invite ...) and below it the title of the page or the name of the server, as a
    link and cut if it is long - beside the name of a server how big it is. An address so long that no title fits beside it
    leaves the title as plain text."""
    if not cards:
        return []

    each: int = (room - 2 * len(cards)) // len(cards)  # (every block follows a blank line)
    blocks: list[str] = []
    for card in cards:
        kind: str = "invite" if isinstance(card, InviteCard) else card.kind
        title: str = card.name if isinstance(card, InviteCard) else card.title
        stats: str = (
            f" {invite_stats(card, language)}" if isinstance(card, InviteCard) and invite_stats(card, language) else ""
        )
        header: str = translate(language, f"global_chat.message.share.{kind}")
        target: str = _link_target(card.url)
        space: int = each - len(header) - 1 - len(stats)  # (the line break behind the header, the numbers behind the name)
        title_room: int = space - len(target) - len("[]()")
        if title_room >= LINK_TITLE_MIN_CHARS:
            line: str = f"[{_fit(title, min(title_room, LINK_TITLE_MAX_CHARS))}]({target})"
        else:
            line = _fit(title, min(space, LINK_TITLE_MAX_CHARS))
        blocks.append(f"{header}\n{line}{stats}")
    return blocks


def is_picture(reference: str) -> bool:
    """Whether a picture, GIF or sticker (`attachment://<file>` or an address) can be shown inside an embed: a video and a
    file that was sent as a spoiler cannot - they stay what they are, an attachment of the message."""
    if reference.startswith(ATTACHMENT_SCHEME):
        name: str = reference.removeprefix(ATTACHMENT_SCHEME)
        return not name.startswith(SPOILER_PREFIX) and name.lower().endswith(tuple(IMAGE_EXTENSIONS))
    return not urlsplit(reference).path.lower().endswith(tuple(VIDEO_EXTENSIONS))


def is_video(reference: str) -> bool:
    """Whether a reference (`attachment://<file>` or an address) is a video, going by the end of its name."""
    path: str = urlsplit(reference.removeprefix(ATTACHMENT_SCHEME)).path
    return path.lower().endswith(tuple(VIDEO_EXTENSIONS))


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


def render_user_message(message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The Embed design: the message of a user as an embed - the name of the user is the title (it links to the profile),
    the avatar sits beside it, above it is the rank of the user, the footer tells the server the message comes from, and
    below the text are the links and server invites that were shared, the links to invite the bot and to join the server and
    who sent the message. Pictures are shown inside the embed (up to `EMBED_GALLERY_MAX`).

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
    if message.author.avatar_url:
        main.set_thumbnail(url=message.author.avatar_url)
    origin = message.origin
    if origin is not None:
        main.set_footer(text=server_footer(origin, language), icon_url=origin.icon_url)

    links: list[str] = []
    if message.bot_invite_url:
        links.append(translate(language, "global_chat.message.links.bot", url=message.bot_invite_url))
    if message.invite_url:
        links.append(translate(language, "global_chat.message.links.server", url=message.invite_url))
    account: str = neutralise_mentions((message.author.username or message.author.name).replace("`", "'"))
    sent_by: str = translate(language, "global_chat.message.sent_by", username=account)
    value: str = "\n".join([" ".join(links), sent_by] if links else [sent_by])
    link_cards: list[LinkCard] = [card for card in message.cards if isinstance(card, LinkCard)]
    invite_cards: list[InviteCard] = [card for card in message.cards if isinstance(card, InviteCard)]
    shared: list[LinkCard | InviteCard] = [*link_cards, *invite_cards]
    shared = shared[:LINK_MAX_CARDS]  # (links first, then invites)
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
    references: list[str] = [f"{ATTACHMENT_SCHEME}{file.filename}" for file in message.files]
    references += [*message.media_urls, *thumbnails]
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

    return OutgoingMessage(embeds=tuple(embeds), files=message.files)
