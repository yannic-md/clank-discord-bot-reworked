from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest
from discord import Embed
from discord.ui import Container, LayoutView, MediaGallery, Section, Separator, TextDisplay, Thumbnail

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate, templates_from_data
from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.custom import renderer as custom_module
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.renderer import (
    DesignEmpty,
    DesignTooLong,
    DesignTooMany,
    compose_custom,
    render_custom,
)
from features.global_chat.designs.custom.variables import (
    STAND_INS,
    fill,
    picture_name,
    used_variables,
    visible_variables,
)
from features.global_chat.designs.registry import render_message
from features.global_chat.message_flow.model import (
    BotIdentity,
    ChatMessage,
    LinkCard,
    ReplyPreview,
    bot_identity,
)
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.design_support import chat_message

ENGLISH, GERMAN = SupportedLanguage.ENGLISH, SupportedLanguage.GERMAN
AVATAR = OutgoingFile("avatar.webp", b"beside")
ICON = OutgoingFile("avatar.webp", b"icon")
DRAWN = "attachment://avatar.webp"
STAND_AVATAR = STAND_INS["{user.avatar}"]
STAND_PLAIN = STAND_INS["{user.avatar_original}"]
STAND_SERVER = STAND_INS["{server.icon}"]


def _text(content: str, **fields: object) -> dict[str, object]:
    return {"kind": "text_display", "content": content, **fields}


def _container(*children: Mapping[str, object]) -> dict[str, object]:
    return {"kind": "container", "children": list(children)}


def _gallery(*urls: str) -> dict[str, object]:
    return {"kind": "media_gallery", "items": [{"media_url": url} for url in urls]}


def _separator() -> dict[str, object]:
    return {"kind": "separator", "visible": True, "spacing": 1}


def _nodes(*data: Mapping[str, object], content: str = "") -> CustomTemplate:
    return CustomTemplate.of(PayloadKind.CONTAINER, content, [dict(item) for item in data])


def _embeds(*data: Mapping[str, object], content: str = "") -> CustomTemplate:
    return CustomTemplate.of(PayloadKind.EMBED, content, [dict(item) for item in data])


def _view(template: CustomTemplate, message: ChatMessage, language: SupportedLanguage = ENGLISH) -> LayoutView:
    view = compose_custom(message, language, template).view
    assert isinstance(view, LayoutView)
    return view


def _texts(view: LayoutView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


def _galleries(view: LayoutView) -> list[list[str]]:
    return [[item.media.url for item in child.items] for child in view.walk_children() if isinstance(child, MediaGallery)]


def _shapes(view: LayoutView) -> list[str]:
    return [type(child).__name__ for child in view.walk_children()]


def _embed_dicts(outgoing: OutgoingMessage) -> list[dict[str, Any]]:
    return [dict(embed.to_dict()) for embed in outgoing.embeds]


def _full(**fields: object) -> ChatMessage:
    values: dict[str, object] = {
        "origin": ServerStats(1, "Cool Server", "https://cdn/icon.png", 1234, 3, None, 55),
        "reply": ReplyPreview("Bob", "hi there"),
        "cards": (LinkCard("https://youtu.be/x", "A video", "youtube", "https://cdn/thumb.jpg"),),
        "files": (OutgoingFile("media-1.png", b"x"),),
        "avatar_file": AVATAR,
        "avatar_icon_file": ICON,
        "bot": BotIdentity(99, "Clank"),
    }
    values.update(fields)
    return chat_message(**values)


#
#                                       PLACEHOLDERS
#


def test_placeholders_count_as_shown_only_where_discord_shows_them() -> None:
    text = "{a} `{b}` ```{c}``` ``{d}`` ||{e}|| [{f}](https://x.example/{g}) \\`{h}\\`"

    assert used_variables(text) == ["a", "b", "c", "d", "e", "f", "g", "h"]
    assert visible_variables(text) == ["a", "f", "h"]


@pytest.mark.parametrize(
    ("address", "name"),
    [
        (STAND_AVATAR, "user.avatar"),
        (STAND_SERVER, "server.icon"),
        (" {user.avatar_original} ", "user.avatar_original"),
        ("{user.name}", None),
        ("https://cdn.discordapp.com/embed/avatars/0.png", None),
        ("https://example.org/?clank=user.avatar", None),
        ("", None),
        (None, None),
    ],
)
def test_a_picture_placeholder_is_found_by_its_address(address: str | None, name: str | None) -> None:
    assert picture_name(address) == name


def test_lines_without_a_value_and_dots_that_set_nothing_apart_go() -> None:
    values = {"a": "", "b": "B"}
    text = "top\n\n> {a}\n\nlabel: {a}\n-# {a} · {b}\n{b} · {a}\n{b} · {a} · {b}\n{unknown}\nplain ·"

    assert fill(text, values.get) == "top\n\n-# B\nB\nB · B\n{unknown}\nplain ·"


#
#                                       THE TEMPLATE
#


def test_a_template_is_read_back_from_what_is_stored() -> None:
    template = _embeds({"description": "{message}"}, content="hi")
    again = CustomTemplate.from_data(template.to_data())

    assert again == template and template.design is MessageDesign.CUSTOM_EMBED
    assert template.content == "hi" and template.data == [{"description": "{message}"}]
    assert _nodes().design is MessageDesign.CUSTOM_CONTAINER
    assert CustomTemplate.from_data({"kind": "container", "data": []}) == _nodes()


@pytest.mark.parametrize("stored", [None, "x", {}, {"kind": "text", "data": []}, {"kind": "embed", "data": "x"}])
def test_what_is_no_template_is_not_read(stored: object) -> None:
    assert CustomTemplate.from_data(stored) is None


def test_the_templates_of_a_server_are_read_per_language() -> None:
    template = _embeds({"description": "{message}"})
    stored = {"de": template.to_data(), "en": {"kind": "text"}, "fr": template.to_data()}

    assert templates_from_data(stored) == {SupportedLanguage.GERMAN: template}
    assert templates_from_data(None) == {} and templates_from_data({}) == {}


def test_the_bot_is_known_once_it_logged_in() -> None:
    assert bot_identity(None) is None


#
#                                       CONTAINERS
#


def test_every_placeholder_of_a_text_is_filled_in() -> None:
    names = (
        "{user} {user.mention} {user.name} {user.username} {user.id} {user.rank} {user.level}\n"
        "{server} {server.invite} {server.join}\n{server.name} {server.members} {server.online} {server.bots}\n"
        "{sent_by} {bot} {bot.invite} {bot.name} {unknown}\n{message}"
    )

    text = _texts(_view(_nodes(_text(names)), _full(reply=None, cards=(), files=())))[0]

    first, second, third, fourth, said = text.split("\n")
    assert first == "<@5> <@5> Alice alice_01 5 Newcomer 1"
    assert second == "https://discord.gg/abc https://discord.gg/abc [`📍` Join Server](<https://discord.gg/abc>)"
    assert third == "Cool Server 1,234 55 3"
    assert fourth.startswith("Message sent by `alice_01` https://discord.com/oauth2/authorize?client_id=99")
    assert fourth.endswith(" Clank {unknown}")
    assert said == "Hello world"


def test_numbers_that_are_not_known_are_a_dash_and_an_unknown_server_leaves_its_lines_out() -> None:
    template = _nodes(_text("{server.online} {server.bots}\n{message}"))
    unknown = chat_message(origin=ServerStats(1, "S", None, 2, None, None))
    assert _texts(_view(template, unknown))[0].startswith("— —\n")

    nothing = chat_message(origin=None, invite_url=None)
    template = _nodes(
        _text(
            "{server.name} {server.members} {server.online}\n{server} {server.join}\n{bot} {bot.name}\n"
            "-# {server.name} · {server.members} members\n{user.name}: {message}"
        )
    )
    assert _texts(_view(template, nothing)) == ["Alice: Hello world"]


def test_pictures_stand_where_the_template_put_them() -> None:
    template = _nodes(
        _text("{user.name}", thumbnail_url=STAND_AVATAR),
        _text("original", thumbnail_url=STAND_PLAIN),
        _gallery(STAND_SERVER, "https://example.org/a.png"),
    )

    outgoing = compose_custom(_full(reply=None, cards=(), files=()), ENGLISH, template)

    assert isinstance(outgoing.view, LayoutView)
    pictures = [child.media.url for child in outgoing.view.walk_children() if isinstance(child, Thumbnail)]
    assert pictures == [DRAWN, "https://cdn/alice.png"]
    assert _galleries(outgoing.view) == [["https://cdn/icon.png", "https://example.org/a.png"]]
    assert outgoing.files == (AVATAR,) and outgoing.status_avatar
    assert outgoing.design is MessageDesign.CUSTOM_CONTAINER


def test_a_message_without_the_drawn_picture_shows_the_plain_one_and_uploads_nothing() -> None:
    template = _nodes(_text("{user.name}", thumbnail_url=STAND_AVATAR), _text("{message}"))

    outgoing = compose_custom(chat_message(), ENGLISH, template)

    assert isinstance(outgoing.view, LayoutView)
    assert [c.media.url for c in outgoing.view.walk_children() if isinstance(c, Thumbnail)] == ["https://cdn/alice.png"]
    assert outgoing.files == () and not outgoing.status_avatar

    edited = compose_custom(chat_message(avatar_attached=True), ENGLISH, template)
    assert isinstance(edited.view, LayoutView)
    assert [c.media.url for c in edited.view.walk_children() if isinstance(c, Thumbnail)] == [DRAWN]
    assert edited.files == () and edited.status_avatar


def test_a_place_for_a_picture_that_is_not_there_goes() -> None:
    template = _nodes(
        _text("{message}", thumbnail_url=STAND_SERVER),
        _gallery(STAND_SERVER),
        _text("end"),
    )

    view = _view(template, chat_message(origin=None))

    assert _shapes(view) == ["TextDisplay", "TextDisplay"]


def test_a_reply_media_and_links_go_where_the_template_has_their_placeholders() -> None:
    template = _nodes(
        _container(
            _text("{links}\n{media}\n{reply}", thumbnail_url=STAND_PLAIN),
            _text("{message}"),
        )
    )

    view = _view(template, _full())

    (container,) = view.children
    assert isinstance(container, Container)
    section, gallery, after, said = container.children
    assert isinstance(section, Section) and isinstance(gallery, MediaGallery) and isinstance(after, TextDisplay)
    assert "[A video](https://youtu.be/x)" in _texts(view)[0]
    assert _galleries(view) == [["attachment://media-1.png", "https://cdn/thumb.jpg"]]
    assert "Reply to Bob" in after.content and isinstance(said, TextDisplay) and said.content == "Hello world"


def test_what_has_no_place_in_the_template_stands_at_the_bottom_of_its_last_container() -> None:
    view = _view(_nodes(_container(_text("{user.name}\n{message}"))), _full())

    (container,) = view.children
    assert isinstance(container, Container)
    head, reply, gallery, links = container.children
    assert isinstance(head, TextDisplay) and head.content == "Alice\nHello world"
    assert isinstance(reply, TextDisplay) and "Reply to Bob" in reply.content
    assert isinstance(gallery, MediaGallery)
    assert isinstance(links, TextDisplay) and "https://youtu.be/x" in links.content


def test_what_has_no_place_stands_below_a_template_that_ends_without_a_container() -> None:
    view = _view(_nodes(_container(_text("{message}")), _text("end")), _full(cards=(), files=()))

    assert [type(child) for child in view.children] == [Container, TextDisplay, TextDisplay]


def test_empty_parts_and_the_separators_around_them_go() -> None:
    template = _nodes(
        _separator(),
        _container(_text("{links}")),
        _separator(),
        _text("{message}"),
        _separator(),
        _separator(),
        _text("{reply}"),
        _separator(),
    )

    view = _view(template, chat_message())

    assert [type(child) for child in view.children] == [TextDisplay]


def test_separators_stay_where_nothing_was_left_out() -> None:
    view = _view(_nodes(_text("{message}"), _separator(), _separator()), chat_message())

    assert [type(child) for child in view.children] == [TextDisplay, Separator, Separator]


def test_a_text_that_is_empty_beside_a_picture_stays_as_a_blank_line() -> None:
    view = _view(_nodes(_text("{links}", thumbnail_url=STAND_PLAIN), _text("{message}")), chat_message())

    assert _texts(view) == ["⠀", "Hello world"]


def test_a_message_without_text_says_what_it_carries() -> None:
    message = chat_message(content="", media_urls=("https://cdn/cat.png",))

    view = _view(_nodes(_text("{message}")), message)

    assert "Image" in _texts(view)[0]


def test_a_long_message_and_its_links_are_cut_to_what_discord_takes() -> None:
    cards = (LinkCard("https://example.org/" + "a" * 100, "T" * 100),) * 3
    message = chat_message(content="y" * 4000, cards=cards, reply=ReplyPreview("B" * 80, "c" * 100))

    view = _view(_nodes(_text("x" * 2000), _text("{message}")), message)

    assert sum(len(text) for text in _texts(view)) <= 4000


def test_links_are_left_out_without_room_for_them() -> None:
    message = chat_message(content="y" * 100, cards=(LinkCard("https://youtu.be/x", "A video"),))

    view = _view(_nodes(_text("x" * 3840), _text("{message}")), message)

    assert all("youtu" not in text for text in _texts(view))


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        (_nodes(), DesignEmpty),
        (_nodes(_text("{links}")), DesignEmpty),
        (_nodes(_text("x" * 4000), _text("{message}")), DesignTooLong),
        (_nodes(*[_gallery(*["https://e.org/a.png"] * 10) for _ in range(5)]), DesignTooMany),
    ],
    ids=["nothing", "only what is not there", "too long", "too many pictures"],
)
def test_a_container_that_cannot_be_shown_says_why(template: CustomTemplate, problem: type[Exception]) -> None:
    with pytest.raises(problem):
        compose_custom(chat_message(), ENGLISH, template)


def test_more_components_than_a_message_holds_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(custom_module, "MAX_V2_TOTAL_COMPONENTS", 3)
    template = _nodes(_text("{message}", thumbnail_url=STAND_PLAIN), _text("a"))

    with pytest.raises(DesignTooMany):
        compose_custom(chat_message(), ENGLISH, template)


#
#                                       EMBEDS
#


def test_an_embed_template_is_filled_in() -> None:
    embed = {
        "title": "{user} {sent_by} {server.join} {bot.name}",
        "description": "{reply}\n{message}\n{sent_by}",
        "fields": [
            {"name": "{user.name}", "value": "{server.name}"},
            {"name": "{reply}", "value": "kept"},
            {"name": "gone", "value": "{links}"},
        ],
        "author": {"name": "{user.name}", "icon_url": STAND_AVATAR},
        "footer": {"text": "{user.username}", "icon_url": STAND_SERVER},
    }

    outgoing = compose_custom(_full(reply=None, cards=(), files=()), ENGLISH, _embeds(embed, content="{user} says"))

    assert outgoing.content == "<@5> says" and outgoing.view is None
    (shown,) = _embed_dicts(outgoing)
    assert shown["title"] == "@Alice Message sent by alice_01 Join server: https://discord.gg/abc Clank"
    assert shown["description"] == "Hello world\nMessage sent by `alice_01`"
    assert shown["fields"] == [{"name": "Alice", "value": "Cool Server"}, {"name": "⠀", "value": "kept"}]
    assert shown["author"] == {"name": "Alice", "icon_url": DRAWN}
    assert shown["footer"] == {"text": "alice_01", "icon_url": "https://cdn/icon.png"}
    assert outgoing.files == (ICON,) and outgoing.status_avatar  # a small round icon takes the picture for icons
    assert outgoing.design is MessageDesign.CUSTOM_EMBED


def test_a_large_picture_takes_the_shape_that_stands_beside_a_text() -> None:
    embed = {
        "description": "{message}",
        "thumbnail": {"url": STAND_AVATAR},
        "footer": {"text": "a", "icon_url": STAND_AVATAR},
    }

    outgoing = compose_custom(_full(reply=None, cards=(), files=()), ENGLISH, _embeds(embed))

    assert outgoing.files == (AVATAR,)


def test_parts_of_an_embed_that_have_nothing_left_go() -> None:
    embeds = (
        {"description": "{message}", "thumbnail": {"url": STAND_SERVER}, "footer": {"text": "{reply}"}},
        {"title": "{links}", "author": {"name": "{reply}"}},
        {"author": {"name": "x", "icon_url": STAND_SERVER}},
    )

    template = CustomTemplate.of(PayloadKind.EMBED, "", [*embeds, "not an embed"])  # type: ignore[list-item]

    outgoing = compose_custom(chat_message(origin=None), ENGLISH, template)

    first, second = _embed_dicts(outgoing)
    assert first["description"] == "Hello world" and "thumbnail" not in first and "footer" not in first
    assert second["author"] == {"name": "x"}


def test_reply_and_links_go_to_the_bottom_of_the_last_embed() -> None:
    outgoing = compose_custom(_full(files=()), ENGLISH, _embeds({"description": "{message}", "color": 5}))

    first = outgoing.embeds[0]
    assert first.description is not None and first.description.startswith("Hello world\n\n")
    assert "Reply to Bob" in first.description and "https://youtu.be/x" in first.description


@pytest.mark.parametrize(
    "embed", [{"fields": [{"name": "a", "value": "{message}"}], "color": 5}, {"description": "d" * 4090, "color": 5}]
)
def test_what_does_not_fit_into_the_last_embed_gets_its_own(embed: dict[str, object]) -> None:
    outgoing = compose_custom(_full(files=()), ENGLISH, _embeds(embed))

    assert len(outgoing.embeds) == 2
    assert "Reply to Bob" in str(outgoing.embeds[1].description) and outgoing.embeds[1].colour is not None


def test_a_template_of_only_a_text_above_gets_embeds_for_what_it_has_no_place_for() -> None:
    message = _full(files=(), media_urls=("https://cdn/a.png",))

    outgoing = compose_custom(message, ENGLISH, _embeds(content="{message}"))

    assert outgoing.content == "Hello world"
    description: str | None = outgoing.embeds[0].description
    assert description is not None and "Reply to Bob" in description
    assert outgoing.embeds[0].image.url == "https://cdn/a.png"


def test_pictures_go_into_the_embed_that_has_their_placeholder_as_one_gallery() -> None:
    message = chat_message(media_urls=("https://cdn/1.png", "https://cdn/2.png", "https://cdn/clip.mp4"))
    template = _embeds({"title": "t", "description": "{media}\n{message}"}, {"description": "last"})

    outgoing = compose_custom(message, ENGLISH, template)

    assert [embed.image.url for embed in outgoing.embeds] == ["https://cdn/1.png", "https://cdn/2.png", None]
    assert outgoing.embeds[0].url == outgoing.embeds[1].url == "https://discord.com/users/5"


def test_pictures_get_their_own_embed_if_the_last_one_has_a_picture() -> None:
    template = _embeds({"description": "{message}", "image": {"url": "https://cdn/own.png"}})

    outgoing = compose_custom(chat_message(media_urls=("https://cdn/1.png",)), ENGLISH, template)

    assert [embed.image.url for embed in outgoing.embeds] == ["https://cdn/own.png", "https://cdn/1.png"]


def test_pictures_without_any_embed_get_one() -> None:
    outgoing = compose_custom(chat_message(media_urls=("https://cdn/1.png",)), ENGLISH, _embeds(content="{message}"))

    assert [embed.image.url for embed in outgoing.embeds] == ["https://cdn/1.png"]


def test_a_long_message_fits_into_a_field_of_an_embed() -> None:
    template = _embeds({"fields": [{"name": "n", "value": "{message}"}]})

    outgoing = compose_custom(chat_message(content="y" * 2000), ENGLISH, template)

    assert len(str(outgoing.embeds[0].fields[0].value)) == 1024


def test_links_leave_room_for_the_message_they_share_an_embed_text_with() -> None:
    template = _embeds({"description": "d" * 2500 + "\n{message}\n{links}"})
    cards = tuple(LinkCard(f"https://example.com/{number}", "T" * 200, "link") for number in range(6))

    (embed,) = compose_custom(chat_message(content="y" * 2000, cards=cards), ENGLISH, template).embeds

    assert embed.description is not None and len(embed.description) <= 4096
    assert "y" * 990 in embed.description
    assert "https://example.com/0" in embed.description


@pytest.mark.parametrize("static", [0, 2500])
def test_a_message_on_a_line_of_its_own_is_cut_so_that_its_line_break_fits_too(static: int) -> None:
    template = _embeds({"description": "d" * static + "\n{message}\n{server.name}"})

    (embed,) = compose_custom(chat_message(content="y" * 4096), ENGLISH, template).embeds

    assert embed.description is not None and len(embed.description) == 4096


def test_the_line_break_of_the_message_counts_in_a_container_too() -> None:
    template = _nodes(_text("x" * 3000 + "\n{message}\n{server.name}"))

    (text,) = _texts(_view(template, chat_message(content="y" * 2000)))

    assert len(text) == 4000


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        (_embeds(), DesignEmpty),
        (_embeds(*[{"description": "a"} for _ in range(11)]), DesignTooMany),
        (_embeds(*[{"description": "a" * 4000} for _ in range(2)]), DesignTooLong),
        (_embeds({"title": "x" * 250 + "{user.id}{user.id}{user.id}{user.id}{user.id}{user.id}{user.id}"}), DesignTooLong),
    ],
    ids=["nothing", "too many", "too long", "a title too long"],
)
def test_embeds_that_cannot_be_shown_say_why(template: CustomTemplate, problem: type[Exception]) -> None:
    with pytest.raises(problem):
        compose_custom(chat_message(), ENGLISH, template)


#
#                                       FALLING BACK
#


def test_a_template_that_cannot_be_shown_gives_no_message() -> None:
    assert render_custom(chat_message(), ENGLISH, _nodes()) is None


def test_a_template_that_breaks_the_renderer_gives_no_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object) -> None:
        raise KeyError("x")

    monkeypatch.setattr(custom_module, "compose_custom", broken)

    assert render_custom(chat_message(), ENGLISH, _nodes(_text("{message}"))) is None


def test_the_container_design_is_used_if_the_own_one_cannot_be() -> None:
    template = _nodes(_text("{message}"))

    own = render_message(MessageDesign.CUSTOM_CONTAINER, chat_message(), ENGLISH, template)
    assert own.design is MessageDesign.CUSTOM_CONTAINER

    for broken in (None, _nodes(), _embeds({"description": "x"})):
        shown = render_message(MessageDesign.CUSTOM_CONTAINER, chat_message(), ENGLISH, broken)
        assert shown.design is MessageDesign.CONTAINER

    embed = render_message(MessageDesign.CUSTOM_EMBED, chat_message(), ENGLISH, fallback=MessageDesign.CLASSIC)
    assert embed.design is MessageDesign.CLASSIC


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
def test_the_examples_show_everything_a_design_has_to(kind: PayloadKind, language: SupportedLanguage) -> None:
    template = example_template(kind, language)

    outgoing = compose_custom(_full(), language, template)

    shown = " ".join(
        [*(_texts(outgoing.view) if isinstance(outgoing.view, LayoutView) else [])]
        + [str(Embed.to_dict(embed)) for embed in outgoing.embeds]
    )
    for part in (
        "Alice",
        "alice_01",
        "Cool Server",
        "https://discord.gg/abc",
        "Hello world",
        DRAWN if outgoing.view is None else "",
    ):
        assert part in shown
    assert outgoing.design is template.design
    assert replace(template) == template
