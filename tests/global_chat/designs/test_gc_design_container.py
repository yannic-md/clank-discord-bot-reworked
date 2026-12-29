from dataclasses import replace
from itertools import product
from typing import Any

import pytest
from discord import ComponentType
from discord.ui import Container, LayoutView, MediaGallery, Section, Separator, TextDisplay

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import (
    LINK_MAX_CARDS,
    MESSAGE_AVATAR_SIZE,
    MESSAGE_MAX_LENGTH,
    MESSAGE_THUMBNAIL_SIZE,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.container import render_container
from features.global_chat.designs.registry import CUSTOM_DESIGNS, DEFAULT_DESIGN, DESIGNS, render_message
from features.global_chat.message_flow.model import ChatAuthor, InviteCard, LinkCard, ReplyPreview
from tests.global_chat.design_support import (
    chat_message as _message,
)
from tests.global_chat.design_support import (
    container_of as _container,
)
from tests.global_chat.design_support import (
    galleries_of as _galleries,
)
from tests.global_chat.design_support import (
    origin as _origin,
)
from tests.global_chat.design_support import (
    text_of as _text_of,
)
from tests.global_chat.design_support import (
    thumbnails as _pictures,
)

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
AVATAR = OutgoingFile("avatar.webp", b"picture")


def _view(language: SupportedLanguage = ENGLISH, **fields: object) -> LayoutView:
    view = render_container(_message(**fields), language).view
    assert isinstance(view, LayoutView)
    return view


def _texts(view: LayoutView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


def test_a_message_is_the_author_and_their_text_beside_their_picture_and_below_a_line_the_server() -> None:
    outgoing = render_container(_message(), ENGLISH)

    assert (outgoing.content, outgoing.embeds, outgoing.files) == (None, (), ())
    assert (outgoing.design, outgoing.status_avatar) == (MessageDesign.CONTAINER, False)
    view = outgoing.view
    assert isinstance(view, LayoutView)
    header, sender, line, footer = _container(view).children
    assert isinstance(header, Section) and isinstance(footer, Section)
    assert _text_of(sender) == "\u2800\n-# › Message sent by `alice_01`"  # above the line, a blank line above it
    assert isinstance(line, Separator) and line.visible
    assert _text_of(header).split("\n") == [
        "-# Rangname 🗴 Level - 1",  # (no rank names yet)
        "### [`👤` › Alice](https://discord.com/users/5)",  # the name leads to the profile
        "Hello world",
    ]
    assert _text_of(footer).split("\n") == [
        "[`📍` Join Server](https://discord.gg/abc)",
        "",
        "-# Cool Server (`👥1,234` - `🤖3`)",
        "-# › All about games",
    ]
    assert _pictures(view) == ["https://cdn/alice.png", "https://cdn/icon.png"]
    assert view.timeout is None
    assert not view.is_dispatchable()  # no buttons: links are text


def test_the_picture_of_the_author_is_sent_in_the_large_size_and_every_other_one_small() -> None:
    cards = (LinkCard("https://example.com/p", "A page", "link", "https://example.com/preview.png"),)

    payload: Any = _view(cards=cards).to_components()

    (container,) = payload
    sections = [part for part in container["components"] if part["type"] == ComponentType.section.value]
    # the picture of the author, the one of the page and the one of the server
    assert [section["accessory"]["size"] for section in sections] == [
        MESSAGE_AVATAR_SIZE,
        MESSAGE_THUMBNAIL_SIZE,
        MESSAGE_THUMBNAIL_SIZE,
    ]
    assert (MESSAGE_AVATAR_SIZE, MESSAGE_THUMBNAIL_SIZE) == (1, 4)  # "Large" and "Small" for Discord


def test_the_texts_follow_the_language_of_the_server_that_receives_it() -> None:
    view = _view(GERMAN)

    sender, footer = _texts(view)[-2:]
    assert sender.endswith("-# › Nachricht gesendet von `alice_01`")
    assert footer.startswith("[`📍` Server beitreten](")
    assert "(`👥1.234` - `🤖3`)" in footer


def test_a_message_without_picture_server_or_invite_is_just_the_texts() -> None:
    view = _view(author=ChatAuthor(5, "Alice", None), origin=None, invite_url=None)

    header, sender = _container(view).children  # nothing is known about the server: no line, nothing below it
    assert all(isinstance(child, TextDisplay) for child in (header, sender))
    assert _text_of(sender) == "\u2800\n-# › Message sent by `Alice`"
    assert _pictures(view) == []


def test_a_server_without_a_picture_or_invite_has_its_line_as_text() -> None:
    view = _view(origin=_origin(icon=None), invite_url=None)

    footer = _container(view).children[-1]
    assert isinstance(footer, TextDisplay)
    assert footer.content == "-# Cool Server (`👥1,234` - `🤖3`)\n-# › All about games"


def test_a_server_that_says_nothing_about_itself_has_only_its_name_below_the_line() -> None:
    view = _view(origin=replace(_origin(icon=None), description=None), invite_url=None)

    footer = _container(view).children[-1]
    assert isinstance(footer, TextDisplay)
    assert footer.content == "-# Cool Server (`👥1,234` - `🤖3`)"


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_whom_a_message_answers_stands_below_it(language: SupportedLanguage) -> None:
    view = _view(language, reply=ReplyPreview("Bob", "What about it?"))

    header, gap, answer, line, _footer = _container(view).children
    assert _text_of(header).endswith("\nHello world")
    assert isinstance(gap, Separator) and not gap.visible
    heading = translate(language, "global_chat.message.reply.heading", name="Bob")
    sender = translate(language, "global_chat.message.sent_by", username="alice_01")
    assert heading.startswith("`↪️` **› ") and _text_of(answer) == f"{heading}\n> What about it?\n\n{sender}"
    assert isinstance(line, Separator) and line.visible


def test_an_answer_to_a_deleted_message_says_that_it_is_gone() -> None:
    answer = _container(_view(reply=ReplyPreview(None, ""))).children[2]

    assert _text_of(answer).startswith(translate(ENGLISH, "global_chat.message.reply.heading_gone") + "\n> ")


def test_whom_a_message_answers_and_a_link_without_a_picture_are_one_block() -> None:
    view = _view(reply=ReplyPreview("Bob", "Who is in?"), cards=(LinkCard("https://example.com/p", "A page", "link"),))

    _header, _gap, block, _line, _footer = _container(view).children
    assert _text_of(block) == (
        "`↪️` **› Reply to Bob**\n> Who is in?\n\n`🔗` **› Link Shared!**\n**[A page](https://example.com/p)**"
        "\n\n-# › Message sent by `alice_01`"
    )


def test_the_picture_with_the_status_is_uploaded_with_the_message_and_shown_instead_of_the_plain_one() -> None:
    outgoing = render_container(_message(avatar_file=AVATAR), ENGLISH)

    assert isinstance(outgoing.view, LayoutView)
    assert _pictures(outgoing.view)[0] == "attachment://avatar.webp"
    assert outgoing.files == (AVATAR,) and outgoing.status_avatar


def test_an_edit_of_a_copy_with_the_status_picture_refers_to_the_one_it_has() -> None:
    outgoing = render_container(_message(avatar_attached=True), ENGLISH)

    assert isinstance(outgoing.view, LayoutView)
    assert _pictures(outgoing.view)[0] == "attachment://avatar.webp"
    assert outgoing.files == () and outgoing.status_avatar  # nothing is uploaded again


def test_files_and_media_are_a_gallery_below_the_text_and_spoilers_stay_hidden() -> None:
    files = (OutgoingFile("media-1.png", b"x"), OutgoingFile("SPOILER_media-2.png", b"y"))

    view = _view(files=files, media_urls=("https://tenor.example/a.gif",), content="")

    (gallery,) = _galleries(view)
    assert [(item.media.url, item.spoiler) for item in gallery.items] == [
        ("attachment://media-1.png", False),
        ("attachment://SPOILER_media-2.png", True),
        ("https://tenor.example/a.gif", False),
    ]
    assert _texts(view)[0].endswith("\n" + translate(ENGLISH, "global_chat.message.attached.image", count=3))
    assert _container(view).children[1] is gallery  # directly below the text


def test_more_media_than_fit_into_one_gallery_go_into_a_second_one() -> None:
    urls = tuple(f"https://tenor.example/{number}.gif" for number in range(MAX_V2_MEDIA_GALLERY_ITEMS + 2))

    galleries = _galleries(_view(media_urls=urls))

    assert [len(gallery.items) for gallery in galleries] == [MAX_V2_MEDIA_GALLERY_ITEMS, 2]


def test_a_message_without_text_and_media_has_no_text_of_its_own() -> None:
    view = _view(content="")

    assert len(_texts(view)) == 3  # the author, who sent it and the server


def test_links_and_invites_are_blocks_below_the_text_each_with_its_picture() -> None:
    cards = (
        LinkCard("https://example.com/p", "A page", "link"),
        LinkCard("https://www.youtube.com/watch?v=abc", "A video", "youtube", "https://i.ytimg.com/a.jpg"),
        InviteCard("https://discord.gg/xyz", "Other Server", 50, 10, "https://cdn/other.png"),
    )

    view = _view(cards=cards)

    _header, _gap, links, video, invite, sender, _line, _footer = _container(view).children
    assert _text_of(sender).startswith("\u2800\n")  # after a picture it is a text of its own, with its blank line
    assert _text_of(links) == (  # no picture: just text, in one block with the next one
        "`🔗` **› Link Shared!**\n**[A page](https://example.com/p)**\n\n"
        "`📺` **› YouTube Video Shared!**\n**[A video](https://www.youtube.com/watch?v=abc)**"
    )
    assert isinstance(video, MediaGallery)  # the picture of a video is large ...
    assert [item.media.url for item in video.items] == ["https://i.ytimg.com/a.jpg"]
    assert _text_of(invite) == (
        "`📨` **› Server Invite Shared!**\n**[Other Server](https://discord.gg/xyz)**\n-# `🟢10` · `👥50`"
    )
    assert "https://cdn/other.png" in _pictures(view)  # ... the one of a server small beside its name


def test_the_picture_of_another_page_stands_small_beside_its_title_and_an_invite_may_have_no_numbers() -> None:
    cards = (
        LinkCard("https://example.com/p", "A page", "link", "https://example.com/preview.png"),
        InviteCard("https://discord.gg/xyz", "Other Server"),
    )

    view = _view(cards=cards, reply=ReplyPreview("Bob", "q"))

    _header, _gap, answer, page, invite, _line, _footer = _container(view).children
    assert _text_of(answer).endswith("\n> q")  # a block of its own: the page has a picture beside its text
    assert isinstance(page, Section) and _galleries(view) == []
    assert "https://example.com/preview.png" in _pictures(view)
    assert _text_of(invite) == (
        "`📨` **› Server Invite Shared!**\n**[Other Server](https://discord.gg/xyz)**\n\n-# › Message sent by `alice_01`"
    )


def test_a_note_above_the_message_is_part_of_the_view_but_not_of_the_container() -> None:
    view = render_container(_message(), ENGLISH, heading="Someone mentioned you").view

    assert isinstance(view, LayoutView)
    note, container = view.children
    assert isinstance(note, TextDisplay) and note.content == "Someone mentioned you"
    assert isinstance(container, Container)


def test_nothing_in_a_name_or_a_server_name_pings_or_formats() -> None:
    view = _view(
        author=ChatAuthor(5, "@everyone <@&7> [x](y)", None, "@here"),
        origin=_origin(name="@here `a` [y](u)"),
    )

    shown = "\n".join(_texts(view))
    assert "@everyone" not in shown and "@here" not in shown and "<@&7>" not in shown
    assert "### [`👤` › " in shown and "(x)(y)](https://discord.com/users/5)" in shown  # no second link in the name
    assert "-# @\u200bhere 'a' (y)(u) (`👥" in shown  # nothing in the name of the server formats or links


@pytest.mark.parametrize(
    "name", ["Join https://evil.example", "discord.gg/abc", "www.evil.example", "discord.com/invite/abc"]
)
def test_a_server_name_with_an_address_is_shown_as_code_so_that_it_is_no_link(name: str) -> None:
    footer = _texts(_view(origin=_origin(name=name)))[-1]

    assert f"-# `{name}` (`👥" in footer


#
#                                       LIMITS OF DISCORD
#


LONG_TITLE = "x[*_~|" * 200
LONG_URL = "https://example.com/" + "a" * 700
CARD_SETS: tuple[tuple[LinkCard | InviteCard, ...], ...] = (
    (),
    tuple(LinkCard(LONG_URL, LONG_TITLE, "youtube", "https://i.example/a.jpg") for _ in range(LINK_MAX_CARDS)),
    tuple(InviteCard(LONG_URL, LONG_TITLE, 10**9, 10**8, "https://cdn/i.png") for _ in range(LINK_MAX_CARDS)),
    tuple(LinkCard(LONG_URL, LONG_TITLE, "link", "https://i.example/a.jpg") for _ in range(LINK_MAX_CARDS + 2)),
)
CONTENTS = ("", "y" * MESSAGE_MAX_LENGTH, "z" * 9000)
MEDIA = ((), tuple(f"https://tenor.example/{number}.gif" for number in range(14)))
REPLIES = (None, ReplyPreview("B" * 100, "q|" * 300))
HEADINGS = (None, "h" * 500)


@pytest.mark.parametrize(
    ("cards", "content", "media", "reply", "heading"), list(product(CARD_SETS, CONTENTS, MEDIA, REPLIES, HEADINGS))
)
def test_every_combination_stays_within_the_limits_of_components(
    cards: tuple[LinkCard | InviteCard, ...],
    content: str,
    media: tuple[str, ...],
    reply: ReplyPreview | None,
    heading: str | None,
) -> None:
    message = _message(
        author=ChatAuthor(5, "A" * 32, "https://cdn/alice.png", "a" * 32),
        content=content,
        origin=_origin(name="S" * 300),
        media_urls=media,
        reply=reply,
        cards=cards,
        avatar_file=AVATAR,
    )

    view = render_container(message, GERMAN, heading=heading).view

    assert isinstance(view, LayoutView)
    assert view.content_length() <= MAX_V2_TOTAL_TEXT_LENGTH
    assert view.total_children_count <= MAX_V2_TOTAL_COMPONENTS
    assert all(1 <= len(gallery.items) <= MAX_V2_MEDIA_GALLERY_ITEMS for gallery in _galleries(view))
    assert all(text for text in _texts(view))  # Discord refuses an empty text
    assert view.to_components()


#
#                                       DESIGNS
#


def test_every_design_that_can_be_chosen_can_be_rendered_and_says_which_it_is() -> None:
    assert set(DESIGNS) | CUSTOM_DESIGNS == set(MessageDesign)
    assert not set(DESIGNS) & CUSTOM_DESIGNS
    assert DEFAULT_DESIGN is MessageDesign.CONTAINER

    for design in DESIGNS:
        assert render_message(design, _message(), ENGLISH).design is design


@pytest.mark.parametrize(
    ("fields", "picture", "uploaded"),
    [
        ({}, "https://cdn/alice.png", ()),
        ({"avatar_file": AVATAR}, "attachment://avatar.webp", (AVATAR,)),
        ({"avatar_attached": True}, "attachment://avatar.webp", ()),  # an edit: nothing is uploaded again
    ],
    ids=["plain", "with the status", "edit of a copy with the status"],
)
def test_the_classic_design_is_an_embed_with_the_same_picture_of_the_author(
    fields: dict[str, object], picture: str, uploaded: tuple[OutgoingFile, ...]
) -> None:
    outgoing = render_message(MessageDesign.CLASSIC, _message(**fields), ENGLISH)

    assert outgoing.view is None and outgoing.files == uploaded
    assert outgoing.status_avatar is (picture.startswith("attachment://"))
    assert outgoing.embeds[0].thumbnail.url == picture


@pytest.mark.parametrize("design", list(DESIGNS))
def test_every_design_says_who_sent_the_message_even_when_it_is_full(design: MessageDesign) -> None:
    long = "x" * 300
    message = _message(
        content="y" * MESSAGE_MAX_LENGTH,
        reply=ReplyPreview(long, long),
        cards=tuple(LinkCard(f"https://example.org/{'a' * 1500}", long) for _ in range(LINK_MAX_CARDS)),
        media_urls=("https://cdn/cat.png",),
    )

    outgoing = render_message(design, message, ENGLISH)

    name = "alice_01"
    if outgoing.view is not None:
        texts = [child.content for child in outgoing.view.walk_children() if isinstance(child, TextDisplay)]
    else:
        texts = [outgoing.embeds[0].description or "", *(field.value or "" for field in outgoing.embeds[0].fields)]
    # (in a plain message the name links to the profile)
    texts = [text.replace(f"[`{name}`](<https://discord.com/users/5>)", f"`{name}`") for text in texts]
    sent_by = translate(ENGLISH, "global_chat.message.sent_by_beside", username=name)  # (the words themselves)
    assert any(sent_by in text for text in texts)
