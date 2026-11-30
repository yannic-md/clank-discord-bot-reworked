import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from discord import Embed
from discord.components import ActionRow as ActionRowComponent

from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord
from features.misc.builder.embed.session import BuilderSession, is_own_message
from features.misc.builder.embed.util import templates as template_module
from features.misc.builder.embed.util.embed_ops import (
    embed_snippet,
    is_empty_embed,
    move_active_embed,
    move_embed_field,
    non_empty_embeds,
)
from features.misc.builder.embed.util.placement import MAX_ROWS, build_view, import_rows
from features.misc.builder.embed.util.templates import (
    EmbedTemplate,
    delete_user_template,
    embed_image_urls,
    load_user_templates,
    save_user_template,
)
from features.misc.builder.interactive.draft import BUTTONS_PER_ROW, DraftKind
from tests.interactive.screen_support import embed_session

# ------------------------------------------------------------------ fields and embeds


def _fielded() -> Embed:
    embed = Embed()
    for name, inline in (("one", True), ("two", False), ("three", True)):
        embed.add_field(name=name, value=f"{name} value", inline=inline)
    return embed


def test_a_field_changes_places_with_its_neighbour_and_keeps_what_it_says() -> None:
    embed = _fielded()

    move_embed_field(embed, 1, -1)

    assert [(f.name, f.value, f.inline) for f in embed.fields] == [
        ("two", "two value", False),
        ("one", "one value", True),
        ("three", "three value", True),
    ]


def test_a_field_can_also_be_moved_down() -> None:
    embed = _fielded()

    move_embed_field(embed, 0, 1)

    assert [f.name for f in embed.fields] == ["two", "one", "three"]


def test_an_embed_with_nothing_to_show_is_empty() -> None:
    assert is_empty_embed(Embed()) is True


@pytest.mark.parametrize(
    "embed",
    [
        Embed(title="t"),
        Embed(description="d"),
        Embed(url="https://example.com"),
        Embed(colour=0x112233),
        Embed(timestamp=datetime(2026, 1, 1, tzinfo=UTC)),
        Embed().set_author(name="a"),
        Embed().set_footer(text="f"),
        Embed().set_image(url="https://example.com/i.png"),
        Embed().set_thumbnail(url="https://example.com/t.png"),
        Embed().add_field(name="n", value="v"),
    ],
)
def test_anything_visible_makes_an_embed_worth_sending(embed: Embed) -> None:
    assert is_empty_embed(embed) is False


def test_the_empty_embeds_are_left_out_of_what_is_sent() -> None:
    keep = Embed(title="Keep")

    assert non_empty_embeds([Embed(), keep, Embed()]) == [keep]


def test_the_active_embed_moves_and_stays_the_active_one() -> None:
    session = embed_session()
    first, second, third = Embed(title="1"), Embed(title="2"), Embed(title="3")
    session.embeds[:] = [first, second, third]
    session.active_embed_index = 1

    move_active_embed(session, -1)
    assert session.embeds == [second, first, third] and session.active_embed is second

    move_active_embed(session, 2)  # the one that was moved up goes to the end, the last one takes its place
    assert session.embeds == [third, first, second] and session.active_embed_index == 2 and session.active_embed is second


def test_an_embed_is_shown_by_its_title_or_else_its_description() -> None:
    assert embed_snippet(Embed(title="  Title  ", description="d")) == "Title"
    assert embed_snippet(Embed(description="Description")) == "Description"
    assert embed_snippet(Embed()) is None
    assert embed_snippet(Embed(title="   ")) is None


def test_a_long_snippet_is_cut_with_an_ellipsis() -> None:
    assert embed_snippet(Embed(title="x" * 50)) == "x" * 39 + "…"
    assert embed_snippet(Embed(title="x" * 40)) == "x" * 40
    assert embed_snippet(Embed(title="abcdef"), max_length=4) == "abc…"


# ------------------------------------------------------------------ the session


def test_a_session_starts_with_one_empty_embed_and_no_text() -> None:
    session = embed_session()

    assert len(session.embeds) == 1 and is_empty_embed(session.active_embed)
    assert session.message_content is None


def test_the_text_of_the_message_is_none_until_there_is_one() -> None:
    session = embed_session()
    session.content = "Hello"

    assert session.message_content == "Hello"


def test_the_target_channel_is_the_chosen_one_or_else_the_one_the_command_ran_in() -> None:
    session = embed_session()
    assert session.target_channel is session.slashcmd_channel

    chosen = SimpleNamespace(id=9)
    session.channel = chosen  # type: ignore[assignment]
    assert session.target_channel is chosen  # type: ignore[comparison-overlap]


def test_a_message_is_the_bots_own_when_its_author_is_the_bot() -> None:
    message = SimpleNamespace(author=SimpleNamespace(id=5))

    assert is_own_message(message, SimpleNamespace(id=5)) is True  # type: ignore[arg-type]
    assert is_own_message(message, SimpleNamespace(id=6)) is False  # type: ignore[arg-type]
    assert is_own_message(message, None) is False  # type: ignore[arg-type]


# ------------------------------------------------------------------ stored templates


def _record(*embeds_data: object, name: str = "Rules") -> EmbedTemplateRecord:
    return EmbedTemplateRecord(
        name=name,
        icon="📜",
        content="Text",
        embeds_data=cast(list[dict[str, object]], list(embeds_data)),
        rows_data=[[{"label": "x"}]],
    )


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    store = SimpleNamespace(
        list_user_templates=AsyncMock(return_value=[]), upsert_user_template=AsyncMock(), delete_user_template=AsyncMock()
    )
    monkeypatch.setattr(template_module, "repo", store)
    return store


async def test_the_templates_of_a_user_come_back_as_embeds(repo: SimpleNamespace) -> None:
    repo.list_user_templates.return_value = [_record({"title": "Hello", "fields": [{"name": "n", "value": "v"}]})]

    (template,) = await load_user_templates(7)

    repo.list_user_templates.assert_awaited_once_with(7)
    assert (template.name, template.icon, template.content) == ("Rules", "📜", "Text")
    assert template.button_rows == [[{"label": "x"}]] and template.dropped_embeds == 0
    assert template.embeds[0].title == "Hello" and template.embeds[0].fields[0].name == "n"


@pytest.mark.parametrize("broken", [{"author": "not a dict"}, {"fields": "not a list"}, "not an embed at all"])
async def test_an_embed_that_cannot_be_rebuilt_is_dropped_and_the_rest_still_loads(
    repo: SimpleNamespace, broken: object, caplog: pytest.LogCaptureFixture
) -> None:
    repo.list_user_templates.return_value = [_record({"title": "Fine"}, broken)]

    with caplog.at_level(logging.WARNING, logger="discord"):
        (template,) = await load_user_templates(7)

    assert [embed.title for embed in template.embeds] == ["Fine"] and template.dropped_embeds == 1
    assert "skipping unrebuildable embed" in caplog.text


async def test_a_template_is_stored_by_its_embeds_as_data(repo: SimpleNamespace) -> None:
    template = EmbedTemplate("Rules", "📜", "Text", [Embed(title="Hello")], button_rows=[[{"label": "x"}]])

    await save_user_template(7, template)

    repo.upsert_user_template.assert_awaited_once_with(
        user_id=7,
        name="Rules",
        icon="📜",
        content="Text",
        embeds_data=[dict(Embed(title="Hello").to_dict())],
        rows_data=[[{"label": "x"}]],
    )


async def test_a_template_is_deleted_by_its_name(repo: SimpleNamespace) -> None:
    await delete_user_template(7, "Rules")

    repo.delete_user_template.assert_awaited_once_with(7, "Rules")


def test_the_images_of_the_embeds_are_listed_once_each_without_what_is_no_link() -> None:
    first = Embed().set_image(url="https://cdn.example/a.png").set_thumbnail(url="https://cdn.example/b.png")
    first.set_author(name="a", icon_url="https://cdn.example/c.png").set_footer(text="f", icon_url="attachment://local.png")
    second = Embed().set_image(url="https://cdn.example/a.png").set_thumbnail(url="http://cdn.example/d.png")

    assert embed_image_urls([first, second, Embed()]) == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
        "https://cdn.example/c.png",
        "http://cdn.example/d.png",
    ]


# ------------------------------------------------------------------ the buttons of a message


def _link(label: str) -> dict[str, object]:
    return {"type": 2, "style": 5, "label": label, "url": f"https://example.com/{label}"}


def _row(*labels: str) -> ActionRowComponent:
    data: Any = {"type": 1, "components": [_link(label) for label in labels]}
    return ActionRowComponent(data)


def _session() -> BuilderSession:
    return embed_session()


def test_only_rows_of_buttons_are_taken_over_from_a_message() -> None:
    session = _session()
    message = SimpleNamespace(components=[SimpleNamespace(children=[]), _row("a", "b")])

    import_rows(session, message, {})  # type: ignore[arg-type]

    assert len(session.button_rows) == 1 and len(session.button_rows[0]) == 2


def test_a_row_takes_no_more_buttons_than_fit() -> None:
    session = _session()
    message = SimpleNamespace(components=[_row(*(f"b{n}" for n in range(BUTTONS_PER_ROW + 2)))])

    import_rows(session, message, {})  # type: ignore[arg-type]

    assert [len(row) for row in session.button_rows] == [BUTTONS_PER_ROW]


def test_a_message_takes_no_more_rows_than_fit() -> None:
    session = _session()
    message = SimpleNamespace(components=[_row(f"r{n}") for n in range(MAX_ROWS + 2)])

    import_rows(session, message, {})  # type: ignore[arg-type]

    assert len(session.button_rows) == MAX_ROWS


def test_a_button_that_is_no_longer_in_the_library_is_left_out_of_the_view() -> None:
    session = _session()
    kept = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    session.button_rows = [[999, kept.id]]

    view = build_view(session)

    assert view is not None and [child.row for child in view.children] == [0] and len(view.children) == 1


def test_a_row_of_buttons_that_are_all_gone_leaves_no_view() -> None:
    session = _session()
    session.button_rows = [[999]]

    assert build_view(session) is None
