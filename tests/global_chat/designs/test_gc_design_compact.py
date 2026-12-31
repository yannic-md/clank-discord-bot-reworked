from typing import Any

import pytest
from discord import ComponentType
from discord.ui import LayoutView, Section, Separator

from core.discord_api.limits import MAX_EMBED_DESCRIPTION, MAX_EMBED_GLOBAL_TEXT, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import (
    LINK_MAX_CARDS,
    MESSAGE_COMPACT_AVATAR_SIZE,
    MESSAGE_MAX_LENGTH,
)
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.registry import COMPONENT_DESIGNS, DESIGNS, render_message
from features.global_chat.designs.shared import BLANK_LINE, reply_line
from features.global_chat.message_flow.model import ChatAuthor, InviteCard, LinkCard, ReplyPreview
from tests.global_chat.design_support import chat_message, container_of, galleries_of, origin, text_of, thumbnails

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
AVATAR = OutgoingFile("avatar.webp", b"picture")
NAME = "**[`👤` › Alice](https://discord.com/users/5)** 🗴 Level - 1"  # the level alone, without the rank or its sign
JOIN = "[`📍` Join Server](https://discord.gg/abc)"
SERVER = "Cool Server (`👥1,234` - `🤖3`)"
SENT = "-# › Message sent by `alice_01`"
CLOSING = f"-# {JOIN} · Message sent by `alice_01`"  # the compact embed: both in one line
SENT_BELOW = f"{BLANK_LINE}\n{SENT}"  # the compact container: a blank line above it
CARDS = (
    LinkCard("https://example.org/a", "A page", "youtube", "https://cdn/preview.png"),
    InviteCard("https://discord.gg/xyz", "Other Server", 50, 10, "https://cdn/other.png"),
)
LINK_LINE = "`📺` **› YouTube Video Shared!** [A page](https://example.org/a)"
INVITE_LINE = "`📨` **› Server Invite Shared!** [Other Server](https://discord.gg/xyz) (`🟢10` - `👥50`)"


def _draw(design: MessageDesign, **fields: object) -> OutgoingMessage:
    return render_message(design, chat_message(**fields), ENGLISH)


def _view(**fields: object) -> LayoutView:
    view = _draw(MessageDesign.CONTAINER_COMPACT, **fields).view
    assert isinstance(view, LayoutView)
    return view


#
#                                       THE CONTAINER
#


def test_the_compact_container_is_the_name_and_the_text_beside_a_small_picture_and_one_line_about_the_server() -> None:
    outgoing = _draw(MessageDesign.CONTAINER_COMPACT)
    view = outgoing.view
    assert isinstance(view, LayoutView)

    head, sent, line, footer = container_of(view).children
    assert isinstance(head, Section) and isinstance(line, Separator)
    assert text_of(head).split("\n") == [NAME, "Hello world"]
    assert text_of(sent) == SENT_BELOW
    assert text_of(footer) == f"{JOIN} · {SERVER}"  # nothing about what the server is about
    assert thumbnails(view) == ["https://cdn/alice.png"]  # the server has no picture here
    assert head.accessory.to_component_dict()["size"] == MESSAGE_COMPACT_AVATAR_SIZE
    assert outgoing.design is MessageDesign.CONTAINER_COMPACT and outgoing.files == () and not outgoing.status_avatar


def test_the_compact_container_has_the_answer_above_the_text_and_one_line_per_link_below_it() -> None:
    view = _view(reply=ReplyPreview("Bob", "What about it?"), cards=CARDS, media_urls=("https://cdn/cat.png",))

    head, gallery, sent, _line, _footer = container_of(view).children
    assert text_of(head).split("\n") == [
        NAME,
        "> `↪️` **› Reply to Bob:** What about it?",
        "",
        "Hello world",
        "",
        LINK_LINE,
        INVITE_LINE,
    ]
    assert [item.media.url for item in galleries_of(view)[0].items] == ["https://cdn/cat.png"]
    assert gallery is galleries_of(view)[0]
    assert text_of(sent) == SENT_BELOW  # below the media, above the line
    assert thumbnails(view) == ["https://cdn/alice.png"]  # no pictures of what was shared


def test_the_links_of_a_compact_container_follow_the_text_after_a_blank_line() -> None:
    head = container_of(_view(cards=CARDS)).children[0]

    assert text_of(head).split("\n") == [NAME, "Hello world", "", LINK_LINE, INVITE_LINE]  # no answer: no gap above


def test_the_compact_container_sends_the_drawn_picture_with_it() -> None:
    outgoing = _draw(MessageDesign.CONTAINER_COMPACT, avatar_file=AVATAR)
    view = outgoing.view
    assert isinstance(view, LayoutView)

    assert thumbnails(view) == ["attachment://avatar.webp"]
    assert outgoing.files == (AVATAR,) and outgoing.status_avatar


@pytest.mark.parametrize(
    ("fields", "footer"),
    [
        ({"invite_url": None}, SERVER),
        ({"origin": None}, JOIN),
        ({"origin": origin(name="www.evil.example")}, f"{JOIN} · `www.evil.example` (`👥1,234` - `🤖3`)"),
    ],
)
def test_the_line_about_the_server_shows_what_is_known(fields: dict[str, Any], footer: str) -> None:
    assert text_of(container_of(_view(**fields)).children[-1]) == footer


def test_a_compact_container_without_server_and_picture_is_the_text_alone() -> None:
    author = ChatAuthor(5, "Alice", None, "alice_01")
    view = _draw(MessageDesign.CONTAINER_COMPACT, origin=None, invite_url=None, author=author, content="").view
    assert isinstance(view, LayoutView)

    assert [text_of(child) for child in container_of(view).children] == [NAME, SENT_BELOW]


def test_a_compact_container_without_text_says_what_is_attached() -> None:
    head = container_of(_view(content="", media_urls=("https://cdn/cat.png",))).children[0]

    assert text_of(head).split("\n") == [NAME, translate(ENGLISH, "global_chat.message.attached.image", count=1)]


def test_the_heading_of_the_preview_stands_above_the_compact_container() -> None:
    message = DESIGNS[MessageDesign.CONTAINER_COMPACT](chat_message(), ENGLISH)
    with_heading = _draw_with_heading("Are you sure?")

    assert isinstance(message.view, LayoutView) and len(message.view.children) == 1
    assert [child.type for child in with_heading.children] == [ComponentType.text_display, ComponentType.container]


def _draw_with_heading(heading: str) -> LayoutView:
    view = COMPONENT_DESIGNS[MessageDesign.CONTAINER_COMPACT](chat_message(), ENGLISH, heading=heading).view
    assert isinstance(view, LayoutView)
    return view


def test_the_fullest_compact_container_stays_within_what_discord_takes() -> None:
    long = "x" * 300
    view = _view(
        content="y" * MESSAGE_MAX_LENGTH,
        reply=ReplyPreview(long, long),
        cards=tuple(LinkCard(f"https://example.org/{'a' * 1500}", long) for _ in range(LINK_MAX_CARDS)),
        origin=origin(name=long),
        media_urls=("https://cdn/cat.png",),
    )

    assert view.content_length() <= MAX_V2_TOTAL_TEXT_LENGTH


#
#                                       THE EMBED
#


def test_the_compact_classic_design_is_an_author_line_the_text_one_line_below_it_and_the_footer() -> None:
    outgoing = _draw(MessageDesign.CLASSIC_COMPACT)

    (embed,) = outgoing.embeds
    assert embed.author.name == "Alice 🗴 Level - 1"  # the level alone, without the rank or its sign
    assert embed.author.url == "https://discord.com/users/5" and embed.author.icon_url == "https://cdn/alice.png"
    assert embed.description == f"Hello world\n\n{CLOSING}"
    assert embed.footer.text == "Cool Server (👥1,234 - 🤖3)"  # without what the server is about
    assert embed.footer.icon_url == "https://cdn/icon.png"
    assert embed.title is None and embed.thumbnail.url is None and not embed.fields
    assert outgoing.design is MessageDesign.CLASSIC_COMPACT and outgoing.view is None


def test_the_compact_classic_design_has_the_answer_above_the_text_and_one_line_per_link_below_it() -> None:
    (embed,) = _draw(MessageDesign.CLASSIC_COMPACT, reply=ReplyPreview("Bob", "What about it?"), cards=CARDS).embeds

    assert embed.description is not None
    assert embed.description.split("\n") == [
        "> `↪️` **› Reply to Bob:** What about it?",
        "",
        "Hello world",
        "",
        LINK_LINE,
        INVITE_LINE,
        "",
        CLOSING,
    ]
    assert embed.image.url is None  # no pictures of what was shared


def test_without_an_invite_who_sent_the_message_stands_alone_in_small() -> None:
    (embed,) = _draw(MessageDesign.CLASSIC_COMPACT, invite_url=None).embeds

    assert embed.description == f"Hello world\n\n{SENT}"


@pytest.mark.parametrize(
    ("fields", "files"),
    [({"avatar_file": AVATAR}, (AVATAR,)), ({"avatar_attached": True}, ())],  # (an edit uploads nothing again)
    ids=["send", "edit"],
)
def test_the_author_line_of_the_compact_classic_design_has_the_drawn_picture(
    fields: dict[str, Any], files: tuple[OutgoingFile, ...]
) -> None:
    upload = OutgoingFile("cat.png", b"cat")
    outgoing = _draw(MessageDesign.CLASSIC_COMPACT, files=(upload,), **fields)

    assert outgoing.files == (upload, *files) and outgoing.status_avatar
    assert outgoing.embeds[0].author.icon_url == "attachment://avatar.webp"
    assert [embed.image.url for embed in outgoing.embeds] == ["attachment://cat.png"]  # it is not one of the pictures


@pytest.mark.parametrize("design", list(DESIGNS))
def test_only_the_author_line_of_the_compact_classic_design_takes_the_picture_in_its_shape_for_an_icon(
    design: MessageDesign,
) -> None:
    icon = OutgoingFile("avatar.webp", b"icon")

    outgoing = _draw(design, avatar_file=AVATAR, avatar_icon_file=icon)

    expected = {MessageDesign.CLASSIC_COMPACT: (icon,), MessageDesign.PLAIN: ()}  # (a plain message draws nothing)
    assert outgoing.files == expected.get(design, (AVATAR,))


def test_the_pictures_of_the_compact_classic_design_are_one_gallery() -> None:
    embeds = _draw(MessageDesign.CLASSIC_COMPACT, media_urls=("https://cdn/1.png", "https://cdn/2.png")).embeds

    assert [embed.image.url for embed in embeds] == ["https://cdn/1.png", "https://cdn/2.png"]
    assert {embed.url for embed in embeds} == {"https://discord.com/users/5"}


def test_a_compact_embed_without_text_server_and_invite_says_what_is_attached_or_nothing() -> None:
    (with_file,) = _draw(
        MessageDesign.CLASSIC_COMPACT, content="", origin=None, invite_url=None, media_urls=("https://cdn/cat.png",)
    ).embeds
    (empty,) = _draw(MessageDesign.CLASSIC_COMPACT, content="", origin=None, invite_url=None).embeds

    note = translate(ENGLISH, "global_chat.message.attached.image", count=1)
    assert with_file.description == f"{note}\n\n{SENT}"
    assert with_file.footer.text is None
    assert empty.description == SENT


def test_the_fullest_compact_embed_stays_within_what_discord_takes() -> None:
    long = "x" * 300
    outgoing = _draw(
        MessageDesign.CLASSIC_COMPACT,
        content="y" * MAX_EMBED_GLOBAL_TEXT,
        reply=ReplyPreview(long, long),
        cards=tuple(LinkCard(f"https://example.org/{'a' * 1500}", long) for _ in range(LINK_MAX_CARDS)),
        origin=origin(name=long),
        media_urls=("https://cdn/1.png", "https://cdn/2.png"),
    )

    assert len(outgoing.embeds[0].description or "") <= MAX_EMBED_DESCRIPTION
    assert sum(len(embed) for embed in outgoing.embeds) <= MAX_EMBED_GLOBAL_TEXT


#
#                                       THE ANSWER IN ONE LINE
#


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_an_answer_to_a_message_that_is_gone_is_one_line(language: SupportedLanguage) -> None:
    line = reply_line(ReplyPreview(None, ""), language)

    assert line == translate(language, "global_chat.message.reply.line_gone") and "\n" not in line


@pytest.mark.parametrize(
    ("reply", "quote"),
    [
        (ReplyPreview("Bob", "Two words"), "Two words"),
        (ReplyPreview("Bob", "", placeholder="image"), "[image]"),
        (ReplyPreview("Bob", ""), "…"),
    ],
)
def test_the_line_of_an_answer_quotes_the_text_or_says_what_it_was(reply: ReplyPreview, quote: str) -> None:
    assert reply_line(reply, ENGLISH) == f"> `↪️` **› Reply to Bob:** {quote}"
