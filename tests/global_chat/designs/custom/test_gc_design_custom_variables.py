from collections.abc import Callable, Mapping
from typing import Any

import pytest
from discord import Embed
from discord.ui import MediaGallery, TextDisplay, Thumbnail

from core.enums.language import SupportedLanguage
from core.i18n.translator import lookup, translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.permissions import bot_invite_url
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import STATUS_AVATAR_FILENAME
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.custom.check import DesignProblem, check_design
from features.global_chat.designs.custom.renderer import compose_custom
from features.global_chat.designs.custom.variables import (
    ONCE_VARIABLES,
    PICTURE_VARIABLES,
    REQUIRED,
    STAND_INS,
    TEXT_VARIABLES,
)
from features.global_chat.entrypoints.commands.design_choice.custom_design_tools import (
    CATEGORY_EMOJIS,
    OVERVIEW,
    VARIABLE_GROUPS,
)
from features.global_chat.message_flow.model import BotIdentity, ChatAuthor, ChatMessage, LinkCard, ReplyPreview
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.design_support import chat_message

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
INVITE = "https://discord.gg/abc"
AVATAR_URL = "https://cdn/alice.png"
ICON_URL = "https://cdn/icon.png"
MESSAGE: ChatMessage = chat_message(
    author=ChatAuthor(5, "Alice", AVATAR_URL, "alice.01", level=27),
    origin=ServerStats(1, "Cool Server", ICON_URL, 1234, 3, "All about games", 55),
    reply=ReplyPreview("Bob", "Who is in?"),
    cards=(LinkCard("https://example.com/p", "A page", "link"),),
    bot=BotIdentity(99, "Clank"),
)


def _number(language: SupportedLanguage, value: int) -> str:
    return f"{value:,}".replace(",", "." if language is GERMAN else ",")


def _expected(name: str, language: SupportedLanguage, plain: bool) -> str:
    """What the placeholder `name` stands for in `MESSAGE` - `plain` in the places Discord shows as they are written."""

    def t(key: str, **variables: Any) -> str:
        return translate(language, f"global_chat.message.{key}", **variables)

    sent_by: str = t("sent_by_beside", username="alice.01")
    reply_title: str = t("reply.title", name="Bob")
    reply_text: str = t("reply.excerpt", text="Who is in?")
    join: str = f"{t('join')}: {INVITE}" if plain else t("links.server", url=f"<{INVITE}>")
    values: dict[str, str] = {
        "user": "@Alice" if plain else "<@5>",
        "user.mention": "@Alice" if plain else "<@5>",
        "user.name": "Alice",
        "user.username": "alice.01",
        "user.id": "5",
        "user.rank": translate(language, "global_chat.ranks.names.regular"),
        "user.rank_emoji": "⭐",
        "user.level": "27",
        "user.profile": "https://discord.com/users/5",
        "server": INVITE,
        "server.invite": INVITE,
        "server.join": join,
        "server.name": "Cool Server",
        "server.members": _number(language, 1234),
        "server.online": "55",
        "server.bots": "3",
        "server.description": "› All about games",
        "message": "Hello world",
        "sent_by": sent_by.replace("`", "") if plain else sent_by,
        "reply.title": reply_title,
        "reply.text": reply_text,
        "bot": bot_invite_url(99),
        "bot.invite": bot_invite_url(99),
        "bot.name": "Clank",
    }
    return values[name]


def _embed_of(template: CustomTemplate, message: ChatMessage, language: SupportedLanguage) -> Embed:
    return compose_custom(message, language, template).embeds[0]


def _in_container(text: str, message: ChatMessage, language: SupportedLanguage) -> str:
    template = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": text}])
    view = compose_custom(message, language, template).view
    assert view is not None
    return next(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _in_embed(part: Callable[[str], Mapping[str, object]], read: Callable[[Embed], Any]) -> Any:
    def place(text: str, message: ChatMessage, language: SupportedLanguage) -> str:
        template = CustomTemplate.of(PayloadKind.EMBED, "", [dict(part(text))])
        return str(read(_embed_of(template, message, language)))

    return place


def _above(text: str, message: ChatMessage, language: SupportedLanguage) -> str:
    template = CustomTemplate.of(PayloadKind.EMBED, text, [])
    return str(compose_custom(message, language, template).content)


# every place a builder can put a text into, and whether Discord shows it as it is written
TEXT_PLACES: dict[str, tuple[Callable[[str, ChatMessage, SupportedLanguage], str], bool]] = {
    "container text": (_in_container, False),
    "text above the embeds": (_above, False),
    "embed description": (_in_embed(lambda text: {"description": text}, lambda embed: embed.description), False),
    "embed title": (_in_embed(lambda text: {"title": text}, lambda embed: embed.title), True),
    "field name": (_in_embed(lambda text: {"fields": [{"name": text, "value": "v"}]}, lambda e: e.fields[0].name), True),
    "field value": (_in_embed(lambda text: {"fields": [{"name": "n", "value": text}]}, lambda e: e.fields[0].value), False),
    "footer": (_in_embed(lambda text: {"footer": {"text": text}}, lambda embed: embed.footer.text), True),
    "author": (_in_embed(lambda text: {"author": {"name": text}}, lambda embed: embed.author.name), True),
}
# (those of several lines are looked at on their own; `{media}` is where the pictures of a message
# go, it has no text of its own)
SIMPLE_VARIABLES = tuple(name for name in TEXT_VARIABLES if name not in ("reply", "links", "server.stats", "media"))


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("place", list(TEXT_PLACES))
@pytest.mark.parametrize("name", SIMPLE_VARIABLES)
def test_every_placeholder_has_its_value_in_every_place(name: str, place: str, language: SupportedLanguage) -> None:
    render, plain = TEXT_PLACES[place]

    shown = render(f"«{{{name}}}»", MESSAGE, language)

    assert f"«{_expected(name, language, plain)}»" in shown


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("place", list(TEXT_PLACES))
def test_reply_links_and_the_numbers_of_the_server_stand_in_every_place(place: str, language: SupportedLanguage) -> None:
    render, plain = TEXT_PLACES[place]

    reply = render("«{reply}»", MESSAGE, language)
    links = render("«{links}»", MESSAGE, language)
    stats = render("«{server.stats}»", MESSAGE, language)

    assert "Bob" in reply and "Who is in?" in reply
    assert "A page" in links and "https://example.com/p" in links
    assert "1234" in stats.replace(".", "").replace(",", "") and "3" in stats and ("`" not in stats or not plain)


@pytest.mark.parametrize("place", list(TEXT_PLACES))
def test_nothing_is_left_of_a_placeholder_whose_message_brings_nothing(place: str) -> None:
    render, _ = TEXT_PLACES[place]
    bare = chat_message(origin=None, invite_url=None)
    names = ("reply", "reply.title", "reply.text", "links", "media", "server", "server.join", "server.name")

    shown = render("Text\n" + "\n".join(f"{{{name}}}" for name in names), bare, ENGLISH)

    assert shown.strip() == "Text"


# every place a builder can put a picture into: the data of a template with `address` there, and what reads it back
PICTURE_PLACES: dict[str, tuple[PayloadKind, Callable[[str], Mapping[str, object]], str]] = {
    "picture beside a text": (
        PayloadKind.CONTAINER,
        lambda address: {"kind": "text_display", "content": "{message}", "thumbnail_url": address},
        "thumbnail",
    ),
    "gallery": (
        PayloadKind.CONTAINER,
        lambda address: {"kind": "media_gallery", "items": [{"media_url": address}]},
        "gallery",
    ),
    "embed thumbnail": (PayloadKind.EMBED, lambda address: {"description": "d", "thumbnail": {"url": address}}, "thumbnail"),
    "embed image": (PayloadKind.EMBED, lambda address: {"description": "d", "image": {"url": address}}, "image"),
    "author icon": (PayloadKind.EMBED, lambda address: {"author": {"name": "a", "icon_url": address}}, "author"),
    "footer icon": (PayloadKind.EMBED, lambda address: {"footer": {"text": "f", "icon_url": address}}, "footer"),
}


def _picture(kind: PayloadKind, data: Mapping[str, object], read: str, message: ChatMessage) -> tuple[str, list[bytes]]:
    """The address of the picture that stands where the template has `data`, and what is uploaded with the message."""
    shown = compose_custom(message, ENGLISH, CustomTemplate.of(kind, "", [dict(data)]))
    uploaded: list[bytes] = [file.data for file in shown.files]
    if shown.view is None:
        embed = shown.embeds[0].to_dict()
        part: Any = embed[read]  # type: ignore[literal-required]
        return str(part["icon_url"] if read in ("author", "footer") else part["url"]), uploaded

    wanted = Thumbnail if read == "thumbnail" else MediaGallery
    item: Any = next(item for item in shown.view.walk_children() if isinstance(item, wanted))
    return str(item.media.url if read == "thumbnail" else item.items[0].media.url), uploaded


@pytest.mark.parametrize("written", ["placeholder", "stand-in of the builder"])
@pytest.mark.parametrize("place", list(PICTURE_PLACES))
@pytest.mark.parametrize(
    ("name", "address"), [("user.avatar", AVATAR_URL), ("user.avatar_original", AVATAR_URL), ("server.icon", ICON_URL)]
)
def test_every_picture_placeholder_is_shown_in_every_place(name: str, address: str, place: str, written: str) -> None:
    kind, data, read = PICTURE_PLACES[place]
    typed: str = f"{{{name}}}" if written == "placeholder" else STAND_INS[f"{{{name}}}"]

    shown, files = _picture(kind, data(typed), read, MESSAGE)

    assert (shown, files) == (address, [])


@pytest.mark.parametrize("place", list(PICTURE_PLACES))
def test_the_drawn_picture_of_the_author_is_uploaded_wherever_it_is_shown(place: str) -> None:
    kind, data, read = PICTURE_PLACES[place]
    drawn = chat_message(
        avatar_file=OutgoingFile(STATUS_AVATAR_FILENAME, b"large"),
        avatar_icon_file=OutgoingFile(STATUS_AVATAR_FILENAME, b"small"),
    )

    shown, uploaded = _picture(kind, data("{user.avatar}"), read, drawn)

    # (the small round icons of an author and a footer take the picture that is drawn for them)
    assert shown == f"attachment://{STATUS_AVATAR_FILENAME}"
    assert uploaded == [b"small" if read in ("author", "footer") else b"large"]


def test_the_list_of_the_variables_holds_every_placeholder_once_and_nothing_else() -> None:
    listed = [name for _, entries in VARIABLE_GROUPS for names in entries for name in names]

    assert sorted(listed) == sorted({*TEXT_VARIABLES, *PICTURE_VARIABLES})
    assert [OVERVIEW, *(group for group, _ in VARIABLE_GROUPS)] == list(CATEGORY_EMOJIS)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_placeholder_and_category_is_explained_in_every_language(language: SupportedLanguage) -> None:
    def there(key: str) -> str:
        found = lookup(language, f"global_chat.design.custom.variables.{key}")
        assert found, key
        return found

    for _, entries in VARIABLE_GROUPS:
        for names in entries:
            there(f"about.{names[0].replace('.', '_')}")
    for name, _ in REQUIRED:
        there(f"required_about.{name.replace('.', '_')}")
    for category in CATEGORY_EMOJIS:
        # (Discord takes 100 characters for the label and the description of an option of a dropdown)
        assert 0 < len(there(f"categories.{category}.label")) <= 100
        assert 0 < len(there(f"categories.{category}.description")) <= 100
        if category != OVERVIEW:
            there(f"categories.{category}.info")


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
def test_no_placeholder_of_the_list_counts_as_unknown(kind: PayloadKind) -> None:
    for name in (*TEXT_VARIABLES, *PICTURE_VARIABLES):
        data: Mapping[str, object] = (
            {"kind": "text_display", "content": f"{{{name}}}"}
            if kind is PayloadKind.CONTAINER
            else {"description": f"{{{name}}}"}
        )
        finding = check_design(CustomTemplate.of(kind, "", [dict(data)]), ENGLISH)

        expected = DesignProblem.PICTURE_IN_TEXT if name in PICTURE_VARIABLES else DesignProblem.MISSING
        assert finding is not None and finding.problem in (expected, DesignProblem.EMPTY), name


@pytest.mark.parametrize("name", ONCE_VARIABLES)
def test_a_part_of_the_message_has_one_place_only(name: str) -> None:
    template = CustomTemplate.of(
        PayloadKind.CONTAINER,
        "",
        [{"kind": "text_display", "content": f"{{{name}}}"}, {"kind": "text_display", "content": f"{{{name}}}"}],
    )

    finding = check_design(template, ENGLISH)

    assert finding is not None and (finding.problem, finding.names) == (DesignProblem.DUPLICATE, (name,))


@pytest.mark.parametrize("name", [name for name, _ in REQUIRED])
def test_each_required_placeholder_is_missed_on_its_own(name: str) -> None:
    ways: dict[str, str] = {required: ways[0] for required, ways in REQUIRED}
    text = "\n".join(f"{{{way}}}" for required, way in ways.items() if required not in (name, "user.avatar"))
    block: dict[str, object] = {"kind": "text_display", "content": text}
    if name != "user.avatar":
        block["thumbnail_url"] = STAND_INS["{user.avatar}"]

    finding = check_design(CustomTemplate.of(PayloadKind.CONTAINER, "", [block]), ENGLISH)

    assert finding is not None and (finding.problem, finding.names) == (DesignProblem.MISSING, (name,))
