from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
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

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH, MAX_WEBHOOK_USERNAME
from core.enums.global_chat import MessageDesign, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.config import LINK_CARD_COLOUR, LINK_DESCRIPTION_MAX_CHARS, MESSAGE_THUMBNAIL_SIZE
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.registry import render_message
from features.global_chat.designs.shared import BLANK_LINE
from features.global_chat.message_flow.model import (
    ChatAuthor,
    InviteCard,
    LinkCard,
    LinkLook,
    ReplyPreview,
    linked_media,
)
from features.global_chat.message_flow.rebuild import Rebuilder
from tests.global_chat.design_support import chat_message, origin

ENGLISH, GERMAN = SupportedLanguage.ENGLISH, SupportedLanguage.GERMAN

SENT = "Message sent by [`alice_01`](<https://discord.com/users/5>)"
HEADER = f"-# [`📍` Join Server](<https://discord.gg/abc>) · {SENT}"
BLANK = f"\n{BLANK_LINE}\n"
PAGE = "https://example.org/a"
GIF = "https://cdn/behind-a-link.gif"
TENOR = "https://tenor.com/view/no-gif-27679658"
VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def _draw(language: SupportedLanguage = ENGLISH, **fields: object) -> OutgoingMessage:
    return render_message(MessageDesign.PLAIN, chat_message(**fields), language)


def _view(outgoing: OutgoingMessage) -> LayoutView:
    view = outgoing.view
    assert isinstance(view, LayoutView)
    return view


def _text(language: SupportedLanguage = ENGLISH, **fields: object) -> str:
    first = _view(_draw(language, **fields)).children[0]
    assert isinstance(first, TextDisplay)
    return first.content


def _pictures(items: list[Any]) -> list[str]:
    """What the galleries among `items` show."""
    return [shown.media.url for item in items if isinstance(item, MediaGallery) for shown in item.items]


def _boxes(language: SupportedLanguage = ENGLISH, **fields: object) -> list[Container[LayoutView]]:
    return [item for item in _view(_draw(language, **fields)).children if isinstance(item, Container)]


def _words(box: Container[LayoutView]) -> list[str]:
    return [item.content for item in box.walk_children() if isinstance(item, TextDisplay)]


def test_a_plain_message_is_a_loose_text_under_the_name_and_picture_of_its_author() -> None:
    outgoing = _draw(content="Hello **world**")

    (text,) = _view(outgoing).children  # no container around it
    assert isinstance(text, TextDisplay)
    assert text.content == f"{HEADER}{BLANK}Hello **world**"  # the line above, an empty line, the text as written
    assert (outgoing.username, outgoing.avatar_url) == ("Alice · Cool Server", "https://cdn/alice.png")
    assert outgoing.content is None and outgoing.embeds == ()
    assert outgoing.design is MessageDesign.PLAIN


def test_a_message_below_one_of_the_same_author_starts_with_a_line() -> None:
    line, text = _view(_draw(follows_author=True)).children

    assert isinstance(line, Separator) and line.visible
    assert isinstance(text, TextDisplay) and text.content.startswith(HEADER)  # who sent it is still said


def test_the_line_above_is_in_the_language_of_the_server() -> None:
    header = _text(language=GERMAN).split("\n")[0]

    assert header == (
        "-# [`📍` Server beitreten](<https://discord.gg/abc>) · "
        "Nachricht gesendet von [`alice_01`](<https://discord.com/users/5>)"
    )


def test_a_server_without_an_invite_has_only_the_sender_above_the_text() -> None:
    assert _text(invite_url=None) == f"-# {SENT}{BLANK}Hello world"


def _reply_text(key: str, name: str = "") -> str:
    return translate(ENGLISH, f"global_chat.message.reply.{key}", name=name)


@pytest.mark.parametrize(
    ("reply", "heading", "quote"),
    [
        (ReplyPreview("Bob", "What about it?"), _reply_text("heading", name="Bob"), "> What about it?"),
        (ReplyPreview(None, ""), _reply_text("heading_gone"), _reply_text("gone")),
    ],
    ids=["a text", "deleted"],
)
def test_an_answer_says_whom_it_answers_as_the_container_design_does(reply: ReplyPreview, heading: str, quote: str) -> None:
    assert _text(reply=reply) == f"{HEADER}{BLANK}{heading}\n{quote}\nHello world"


def test_the_files_of_a_plain_message_are_shown_below_it_and_nothing_is_drawn_for_its_author() -> None:
    uploads = (OutgoingFile("cat.png", b"cat"), OutgoingFile("SPOILER_dog.png", b"dog"))

    outgoing = _draw(files=uploads, avatar_file=OutgoingFile("avatar.webp", b"a"), content="")

    assert outgoing.files == uploads and not outgoing.status_avatar
    assert _text(files=uploads, content="") == HEADER  # no empty line below it: there is no text
    (gallery,) = (item for item in _view(outgoing).children if isinstance(item, MediaGallery))
    assert [(shown.media.url, shown.spoiler) for shown in gallery.items] == [
        ("attachment://cat.png", False),
        ("attachment://SPOILER_dog.png", True),
    ]


@pytest.mark.parametrize(
    ("content", "cards", "text"),
    [
        (GIF, (), HEADER),
        (f"look {GIF}", (), f"{HEADER}{BLANK}look {GIF}"),
        (GIF, (LinkCard(PAGE, "A page"),), f"{HEADER}{BLANK}{GIF}"),
    ],
    ids=["only the link", "words and the link", "a card as well"],
)
def test_a_message_that_is_only_a_link_to_a_picture_shows_just_the_picture(
    content: str, cards: tuple[LinkCard, ...], text: str
) -> None:
    sticker = "https://media.discordapp.net/stickers/1.png"
    fields: dict[str, Any] = {
        "content": content,
        "cards": cards,
        "media_urls": (sticker, GIF),
        "link_media": (GIF,),
    }

    assert _text(**fields) == text
    assert _pictures(list(_view(_draw(**fields)).children)) == [sticker, GIF]


def test_a_link_in_angle_brackets_gets_no_preview() -> None:
    content = f"<{PAGE}> and <{GIF}>"

    view = _view(_draw(content=content, cards=(LinkCard(PAGE, "A page"),), media_urls=(GIF,), link_media=(GIF,)))

    assert [type(item) for item in view.children] == [TextDisplay]


def test_a_link_gets_a_box_like_the_preview_of_discord() -> None:
    look = LinkLook("Example", "Carol", "The title", "What it is about", "https://cdn/p.png", colour=0x112233)

    (box,) = _boxes(cards=(LinkCard(PAGE, "The title", look=look),))

    (section,) = box.children
    assert isinstance(section, Section)
    picture = section.accessory
    assert isinstance(picture, Thumbnail)
    assert picture.media.url == "https://cdn/p.png"  # small beside the text
    assert _words(box) == [f"-# Example\n**Carol**\n**[The title]({PAGE})**\nWhat it is about"]
    assert box.accent_colour == 0x112233


@pytest.mark.parametrize(("kind", "large"), [("link", True), ("youtube", False)], ids=["the page wants it large", "a video"])
def test_a_large_picture_of_a_link_stands_below_the_text(kind: str, large: bool) -> None:
    look = LinkLook(title="Title", picture="https://cdn/p.png", large=large)

    (box,) = _boxes(cards=(LinkCard(PAGE, "Title", kind, look=look),))

    assert [type(item) for item in box.children] == [TextDisplay, MediaGallery]
    assert _pictures(list(box.children)) == ["https://cdn/p.png"]
    assert box.accent_colour == LINK_CARD_COLOUR


def test_a_preview_without_a_title_links_its_author() -> None:
    look = LinkLook("X", "Alice (@alice)", "", "A post")

    (box,) = _boxes(cards=(LinkCard(PAGE, "Alice (@alice): A post", "x", look=look),))

    assert _words(box) == [f"-# X\n**[Alice (@alice)]({PAGE})**\nA post"]


@pytest.mark.parametrize(
    ("url", "title", "pictures"),
    [
        ("https://bl4cklist.de/", "bl4cklist.de", []),
        (VIDEO, "www.youtube.com/watch?v=dQw4w9WgXcQ", ["https://img.youtube.com/vi/dQw4w9WgXcQ/hqdefault.jpg"]),
        (TENOR, "tenor.com/view/no-gif-27679658", []),  # (its GIF was not found)
    ],
    ids=["a page", "a video", "a GIF that was not found"],
)
def test_a_link_nothing_is_known_about_gets_a_box_all_the_same(url: str, title: str, pictures: list[str]) -> None:
    (box,) = _boxes(content=f"look {url}")

    assert _words(box) == [f"**[{title}]({url})**"]
    assert _pictures(list(box.children)) == pictures


@pytest.mark.parametrize(
    ("content", "found"),
    [
        (f"see {GIF}", ()),
        ("see https://cdn/cat.png", ()),
        (f"see {TENOR}", (GIF,)),
        ("see https://discord.com/channels/1/2/3", ()),
    ],
    ids=["a picture that was found", "a direct link", "a GIF page", "a message of Discord"],
)
def test_what_is_shown_anyway_and_a_link_to_discord_get_no_box(content: str, found: tuple[str, ...]) -> None:
    assert _boxes(content=content, media_urls=found, link_media=found) == []


def test_the_boxes_of_the_links_stand_in_the_order_of_the_text() -> None:
    boxes = _boxes(content=f"https://first.example then {PAGE}", cards=(LinkCard(PAGE, "Known"),))

    assert [_words(box) for box in boxes] == [
        ["**[first.example](https://first.example)**"],
        [f"**[Known]({PAGE})**"],
    ]


def test_what_a_page_says_neither_formats_nor_pings_nor_links() -> None:
    description = "# big\n\n-# small\n@everyone **bold** <@7> [x](https://evil.example)\n" + "long " * 200
    look = LinkLook(title="Title", description=description)

    (box,) = _boxes(cards=(LinkCard(PAGE, "Title", look=look),))

    said = _words(box)[0].split("\n", 1)[1]
    assert said.startswith("\u200b# big\n\u200b-# small\n")
    assert "@everyone" not in said and "**" not in said and "<@" not in said and "](" not in said
    assert "://" not in said
    assert len(said) <= LINK_DESCRIPTION_MAX_CHARS and said.endswith("\u2026")


def test_an_invite_gets_a_box_with_the_small_picture_of_the_server_and_no_banner() -> None:
    card = InviteCard("https://discord.gg/xyz", "Their Server", 1500, 120, "https://cdn/i.png", 1_600_000_000)

    (box,) = _boxes(cards=(card,), language=ENGLISH)

    section, row = box.children  # no description of the server
    assert isinstance(section, Section)
    picture = section.accessory
    assert isinstance(picture, Thumbnail)
    assert picture.media.url == "https://cdn/i.png"
    assert picture.to_component_dict()["size"] == MESSAGE_THUMBNAIL_SIZE
    assert _words(box) == ["**Their Server**\n`🟢` 120 online · `⚫` 1,500 members\n-# Created: <t:1600000000:D>"]
    assert isinstance(row, ActionRow)
    (button,) = row.children
    assert isinstance(button, Button) and (button.label, button.url) == ("Join Server", "https://discord.gg/xyz")
    assert box.accent_colour is None


def test_an_invite_with_little_to_say_is_a_name_and_a_button() -> None:
    (box,) = _boxes(cards=(InviteCard("https://discord.gg/xyz", "Their Server"),))

    assert [type(item) for item in box.children] == [TextDisplay, ActionRow]
    assert _words(box) == ["**Their Server**"]


def test_a_full_message_stays_within_what_discord_takes() -> None:
    long_look = LinkLook("s" * 500, "a" * 500, "t" * 500, "d " * 2000, "https://cdn/p.png", True)
    url = "https://example.com/" + "x" * 1900
    outgoing = _draw(
        content="y" * 3000,
        reply=ReplyPreview("B" * 80, "q" * 120),
        files=tuple(OutgoingFile(f"{number}.png", b"x") for number in range(4)),
        media_urls=tuple(f"https://cdn/{number}.png" for number in range(6)),
        cards=tuple(LinkCard(url + str(number), "t" * 500, look=long_look) for number in range(5)),
    )

    items = list(_view(outgoing).walk_children())
    assert len(items) <= MAX_V2_TOTAL_COMPONENTS
    assert sum(len(item.content) for item in items if isinstance(item, TextDisplay)) <= MAX_V2_TOTAL_TEXT_LENGTH
    assert len([item for item in items if isinstance(item, Container)]) == 3


@pytest.mark.parametrize(
    ("author", "server", "expected"),
    [
        ("Alice", "My Discord Server", "Alice · My Server"),
        ("CLYDE Barrow", "disdiscordcord fans", "Barrow · fans"),
        ("```Alice```", "Discord", "Alice"),
        ("Discord", "Cool Server", "alice_01 · Cool Server"),
        ("everyone", "Discord", "Unknown"),
        ("here", "clyde", "Unknown"),
    ],
)
def test_the_name_leaves_out_what_discord_refuses(author: str, server: str, expected: str) -> None:
    person = ChatAuthor(5, author, None, "alice_01")

    assert _draw(author=person, origin=origin(name=server)).username == expected


def test_a_name_without_anything_left_and_without_a_server_is_a_stand_in() -> None:
    outgoing = _draw(author=ChatAuthor(5, "discord", None, None), origin=None)

    assert outgoing.username == "Unknown" and outgoing.avatar_url is None


def test_a_long_name_is_cut_to_what_a_webhook_takes() -> None:
    username = _draw(origin=origin(name="s" * 100)).username

    assert username is not None and len(username) == MAX_WEBHOOK_USERNAME and username.startswith("Alice · sss")


def test_the_media_behind_a_link_are_told_apart_in_what_is_stored() -> None:
    stored = [
        {"kind": "url", "source": "link", "url": "https://cdn/a.gif"},
        {"kind": "url", "source": "sticker", "url": "https://cdn/s.png"},
        {"kind": "file", "filename": "cat.png"},
    ]

    assert linked_media(stored) == ("https://cdn/a.gif",)
    assert linked_media(None) == ()


async def test_an_edited_message_shows_its_stickers_and_what_its_new_text_links() -> None:
    stored: list[dict[str, Any]] = [{"kind": "url", "source": "sticker", "url": "https://cdn/s.png"}]
    record = MessageRecord(
        1, MessageType.USER, 5, None, 10, 777, "old", stored, None, MessageStatus.DISTRIBUTED, datetime(2026, 12, 23)
    )
    client = MagicMock()
    client.get_user.return_value = None

    rebuilder = Rebuilder(client, GuildRegistry(), MagicMock())
    chat = await rebuilder.chat(
        record, content="new https://cdn/b.gif", for_edit=True, extra_media=("https://cdn/b.gif",), fetch=False
    )
    view = _view(render_message(MessageDesign.PLAIN, chat, ENGLISH))

    text = view.children[0]
    assert isinstance(text, TextDisplay) and text.content.endswith("new https://cdn/b.gif")
    assert _pictures(list(view.children)) == ["https://cdn/s.png", "https://cdn/b.gif"]
