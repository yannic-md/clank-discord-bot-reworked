from typing import Any

import pytest
from discord.ui import TextDisplay

from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import MESSAGE_AVATAR_SIZE, MESSAGE_THUMBNAIL_SIZE
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.classic import render_classic
from features.global_chat.designs.container import render_container
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.renderer import compose_custom
from features.global_chat.levels.ranks import rank_of
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, InviteCard, LinkCard, ReplyPreview
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.design_support import chat_message, origin

AVATAR = OutgoingFile("avatar.webp", b"drawn")
PHOTO = OutgoingFile("photo.png", b"photo")
HIDDEN_PHOTO = OutgoingFile("SPOILER_secret.png", b"photo", spoiler=True)
REPLY = ReplyPreview("Bob", "Who is in?")
PAGE = LinkCard("https://example.com/p", "A page", "link")
PAGE_WITH_PICTURE = LinkCard("https://example.com/q", "Another page", "link", "https://example.com/preview.png")
VIDEO = LinkCard("https://www.youtube.com/watch?v=abc", "A video", "youtube", "https://i.ytimg.com/a.jpg")
INVITE = InviteCard("https://discord.gg/xyz", "Other Server", 50, 10, "https://cdn/other.png")
UNKNOWN_BOTS = ServerStats(1, "Cool Server", "https://cdn/icon.png", 1234, None, None)

MESSAGES: dict[str, dict[str, Any]] = {
    "plain": {},
    "drawn avatar": {"avatar_file": AVATAR},
    "reply": {"reply": REPLY},
    "reply to a message that is gone": {"reply": ReplyPreview(None, "")},
    "link": {"cards": (PAGE,)},
    "link with a picture": {"cards": (PAGE_WITH_PICTURE,)},
    "video": {"cards": (VIDEO,)},
    "invite": {"cards": (INVITE,)},
    "video, then a link": {"cards": (VIDEO, PAGE)},
    "everything": {"reply": REPLY, "cards": (PAGE, PAGE_WITH_PICTURE, VIDEO, INVITE), "files": (PHOTO, HIDDEN_PHOTO)},
    "only media": {"content": "", "files": (PHOTO,), "media_urls": ("https://tenor.example/a.gif",)},
    "blank lines of the author": {"content": "one\n\n\n\ntwo", "cards": (PAGE,)},
    "very long": {"content": "word " * 790},
    "names that would format": {"author": ChatAuthor(5, "*Al_ice* [x]", "https://cdn/alice.png", "al`ice")},
    "no invite": {"invite_url": None},
    "no server": {"origin": None},
    "nothing about the server": {"origin": None, "invite_url": None},
    "no server icon": {"origin": origin(icon=None)},
    "bots not counted yet": {"origin": UNKNOWN_BOTS},
}


def _components(view: Any) -> Any:
    """The message as Discord takes it, without what makes no visible difference: the angle brackets of the join link (they
    only say "no preview") and space at the end of a text."""

    def normalise(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: normalise(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normalise(item) for item in value]
        if isinstance(value, str):
            return value.replace("(<https://discord.gg/abc>)", "(https://discord.gg/abc)").rstrip()
        return value

    return normalise(view.to_components())


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("name", list(MESSAGES))
def test_the_example_looks_like_the_container_design(name: str, language: SupportedLanguage) -> None:
    message: ChatMessage = chat_message(**MESSAGES[name])
    template = example_template(PayloadKind.CONTAINER, language)

    built_in = render_container(message, language)
    own = compose_custom(message, language, template)

    assert _components(own.view) == _components(built_in.view)
    assert own.files == built_in.files and own.status_avatar == built_in.status_avatar


def test_the_pictures_of_the_example_have_the_sizes_of_the_container_design() -> None:
    message = chat_message(avatar_file=AVATAR)

    shown = compose_custom(
        message, SupportedLanguage.GERMAN, example_template(PayloadKind.CONTAINER, SupportedLanguage.GERMAN)
    )

    assert shown.view is not None
    sizes = [item["accessory"]["size"] for item in shown.view.to_components()[0]["components"] if "accessory" in item]
    assert sizes == [MESSAGE_AVATAR_SIZE, MESSAGE_THUMBNAIL_SIZE]


def _texts(template: CustomTemplate, message: ChatMessage) -> list[str]:
    shown = compose_custom(message, SupportedLanguage.ENGLISH, template)
    assert shown.view is not None
    return [item.content for item in shown.view.walk_children() if isinstance(item, TextDisplay)]


def _one_text(content: str) -> CustomTemplate:
    return CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": content}])


@pytest.mark.parametrize("content", ["{links}\n{message}", "{links}\n{message} {sent_by}", "{sent_by}\n{links}"])
def test_only_the_block_of_the_container_design_is_laid_out_like_it(content: str) -> None:
    (text,) = _texts(_one_text(content), chat_message(cards=(PAGE_WITH_PICTURE,)))

    # (in any other text the links stay text, without their pictures)
    assert "https://example.com/q" in text


@pytest.mark.parametrize(("places", "shown"), [("{reply}", "Who is in?"), ("{links}", "A page")])
def test_the_block_may_have_only_one_of_the_two_places(places: str, shown: str) -> None:
    texts = _texts(_one_text(f"{places}\n-# {{sent_by}}"), chat_message(reply=REPLY, cards=(PAGE,)))

    block = texts[0]
    assert shown in block and block.endswith("`alice_01`") and "\n\n-# Message sent by" in block


LONG_LINKS = tuple(LinkCard(f"https://example.com/{'p' * 150}{number}", "T" * 90, "link") for number in range(8))
MANY_PHOTOS = tuple(OutgoingFile(f"photo-{number}.png", b"photo") for number in range(10))
# (what only an embed can run into: its limits per field, its title and its gallery)
CLASSIC_MESSAGES: dict[str, dict[str, Any]] = {
    **MESSAGES,
    "more links than a field takes": {"cards": LONG_LINKS},
    "everything, very long": {
        "content": "word " * 799,
        "cards": LONG_LINKS,
        "reply": ReplyPreview("B" * 32, "Q " * 300),
        "files": MANY_PHOTOS,
    },
    "reply without text": {"content": "", "reply": REPLY},
    "reply and only media": {"content": "", "reply": REPLY, "files": (PHOTO,)},
    "only a spoiler": {"content": "", "files": (HIDDEN_PHOTO,)},
    "only a document": {"content": "", "files": (OutgoingFile("a.pdf", b"text"),)},
    "server name that would format": {"origin": ServerStats(1, "*Cool* [Server]", None, 5, 2, None, 1)},
    "text that looks like placeholders": {"content": "{sent_by} {links} {0}"},
}


def _embeds(shown: OutgoingMessage) -> list[dict[str, Any]]:
    """The embeds as Discord takes them, without what makes no visible difference: the type every embed has anyway and the
    angle brackets of the join link."""
    embeds: list[dict[str, Any]] = [{**embed.to_dict()} for embed in shown.embeds]
    for embed in embeds:
        embed.pop("type", None)
        for item in embed.get("fields", []):
            item["value"] = item["value"].replace("(<https://discord.gg/abc>)", "(https://discord.gg/abc)")
    return embeds


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("name", list(CLASSIC_MESSAGES))
def test_the_example_of_the_embed_builder_looks_like_the_classic_design(name: str, language: SupportedLanguage) -> None:
    message: ChatMessage = chat_message(**CLASSIC_MESSAGES[name])

    built_in = render_classic(message, language)
    own = compose_custom(message, language, example_template(PayloadKind.EMBED, language))

    assert _embeds(own) == _embeds(built_in)
    assert own.content == built_in.content and own.view is None
    assert own.files == built_in.files and own.status_avatar == built_in.status_avatar


@pytest.mark.parametrize("kind", [PayloadKind.EMBED, PayloadKind.CONTAINER])
def test_the_example_shows_the_rank_of_the_author(kind: PayloadKind) -> None:
    author = ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01", level=50)

    shown = compose_custom(
        chat_message(author=author), SupportedLanguage.GERMAN, example_template(kind, SupportedLanguage.GERMAN)
    )

    if kind is PayloadKind.EMBED:
        (embed,) = shown.embeds
        assert embed.author.name == "Veteran 🗴 Level - 50"
        assert embed.author.icon_url == rank_of(50).icon_url
    else:
        assert shown.view is not None
        texts = [item.content for item in shown.view.walk_children() if isinstance(item, TextDisplay)]
        assert texts[0].startswith("-# 🛡️ Veteran 🗴 Level - 50\n")


def _embed_texts(embed: dict[str, object], **parts: Any) -> OutgoingMessage:
    template = CustomTemplate.of(PayloadKind.EMBED, "", [embed])
    return compose_custom(chat_message(**parts), SupportedLanguage.ENGLISH, template)


def test_the_halves_of_the_reply_stand_where_the_template_wants_them() -> None:
    embed: dict[str, object] = {"title": "{reply.title}", "description": "{reply.text}\n{message}"}

    (answering,) = _embed_texts(embed, reply=ReplyPreview("*Bo*", "Who is in?")).embeds
    (not_answering,) = _embed_texts(embed).embeds

    assert answering.title is not None and "Bo" in answering.title
    assert answering.description is not None and answering.description.count("Who is in?") == 1
    assert not_answering.title is None and "Who is in?" not in str(not_answering.description)


def test_the_links_of_title_and_author_lead_to_the_profile_or_go() -> None:
    embed: dict[str, object] = {
        "title": "{user.name}",
        "url": "{user.profile}",
        "author": {"name": "{user.name}", "url": "{reply}"},
    }

    (shown,) = _embed_texts(embed).embeds

    assert shown.url == "https://discord.com/users/5"
    assert shown.author.url is None
