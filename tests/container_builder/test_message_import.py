from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord import SeparatorSpacing

# noinspection PyProtectedMember
from discord.components import _component_factory

from core.discord_api.limits import MAX_V2_TEXT_DISPLAY_LENGTH
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t
from features.misc.builder.container.util import message_import
from features.misc.builder.container.util.message_import import load_message_into_session
from features.misc.builder.interactive.draft import BUTTONS_PER_ROW
from tests.interactive.screen_support import LANGUAGE, container_session

BOT_ID = 99


def _text(content: str) -> dict[str, object]:
    return {"type": 10, "id": 1, "content": content}


def _link(label: str = "Docs", url: str = "https://example.com") -> dict[str, object]:
    return {"type": 2, "style": 5, "label": label, "url": url}


def _thumbnail(url: str = "https://x/t.png") -> dict[str, object]:
    return {"type": 11, "id": 2, "media": {"url": url}, "description": "A cat", "spoiler": True}


def _separator(*, divider: bool = False) -> dict[str, object]:
    return {"type": 14, "id": 3, "divider": divider, "spacing": 2}


def _gallery(*urls: str) -> dict[str, object]:
    return {"type": 12, "id": 4, "items": [{"media": {"url": url}, "description": None, "spoiler": False} for url in urls]}


def _message(*components: Any, author_id: int = BOT_ID, v2: bool = True, content: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        id=321,
        author=SimpleNamespace(id=author_id),
        flags=SimpleNamespace(components_v2=v2),
        content=content,
        components=[_component_factory(component) for component in components],
    )


@pytest.fixture(autouse=True)
def stored(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(return_value=[])
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(message_import, "list_items_for_message", mock)
    return mock


async def _load(session: ContainerBuilderSession, message: SimpleNamespace) -> tuple[str | None, str | None]:
    return await load_message_into_session(session, message, BOT_ID)  # type: ignore[arg-type]


# ------------------------------------------------------------------ a message of the old kind


async def test_the_text_of_a_classic_message_is_copied_as_a_text_display() -> None:
    session = container_session()

    fatal, notice = await _load(session, _message(v2=False, content="  Hello  "))

    assert fatal is None and notice == t(LANGUAGE, "info.load.not_v2")
    assert [(node.kind, node.content) for node in session.components] == [(ComponentKind.TEXT_DISPLAY, "Hello")]
    assert session.edit_mode is False


async def test_a_text_that_is_longer_than_a_text_display_holds_is_cut() -> None:
    session = container_session()

    await _load(session, _message(v2=False, content="x" * (MAX_V2_TEXT_DISPLAY_LENGTH + 50)))

    assert len(session.components[0].content) == MAX_V2_TEXT_DISPLAY_LENGTH


async def test_a_classic_message_without_text_has_nothing_to_load() -> None:
    session = container_session()

    fatal, notice = await _load(session, _message(v2=False, content="   "))

    assert fatal == t(LANGUAGE, "errors.load_nothing_usable") and notice is None


# ------------------------------------------------------------------ what a message of components v2 is made of


async def test_texts_separators_and_galleries_are_taken_over() -> None:
    session = container_session()
    message = _message(_text("Hello"), _separator(divider=True), _gallery("https://x/1.png", "https://x/2.png"))

    fatal, notice = await _load(session, message)

    assert fatal is None and notice is None
    text, separator, gallery = session.components
    assert text.content == "Hello"
    assert (
        separator.kind is ComponentKind.SEPARATOR
        and separator.visible is True
        and separator.spacing is SeparatorSpacing.large
    )
    assert [item.media_url for item in gallery.gallery_items] == ["https://x/1.png", "https://x/2.png"]


async def test_a_text_with_a_thumbnail_keeps_the_thumbnail() -> None:
    session = container_session()
    section = {"type": 9, "id": 5, "components": [_text("One"), _text("Two")], "accessory": _thumbnail()}

    await _load(session, _message(section))

    (node,) = session.components
    assert node.content == "One\nTwo"
    assert (node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler) == ("https://x/t.png", "A cat", True)


async def test_a_text_with_a_link_button_next_to_it_keeps_the_button() -> None:
    session = container_session()
    section = {"type": 9, "id": 5, "components": [_text("Read")], "accessory": _link()}

    fatal, notice = await _load(session, _message(section))

    (node,) = session.components
    assert node.accessory_item_id is not None and session.library.get(node.accessory_item_id) is not None
    assert notice is None


async def test_a_text_with_a_button_next_to_it_that_cannot_be_taken_over_is_counted() -> None:
    session = container_session()
    section = {
        "type": 9,
        "id": 5,
        "components": [_text("Read")],
        "accessory": {"type": 2, "style": 1, "label": "Plain", "custom_id": "foreign"},
    }

    _, notice = await _load(session, _message(section))

    assert session.components[0].accessory_item_id is None
    assert t(LANGUAGE, "info.load.unsupported", count=1) in (notice or "")


async def test_a_row_of_buttons_is_taken_over_up_to_what_a_row_holds() -> None:
    session = container_session()
    buttons = [_link(f"B{number}") for number in range(BUTTONS_PER_ROW + 2)]

    _, notice = await _load(session, _message({"type": 1, "id": 6, "components": buttons}))

    (row,) = session.components
    assert row.kind is ComponentKind.ACTION_ROW and len(row.item_ids) == BUTTONS_PER_ROW
    assert t(LANGUAGE, "info.load.unsupported", count=2) in (notice or "")  # what did not fit is dropped and counted


async def test_a_row_without_a_button_that_can_be_taken_over_is_dropped() -> None:
    session = container_session()
    select = {"type": 3, "id": 7, "custom_id": "foreign", "options": [{"label": "A", "value": "a"}]}

    fatal, notice = await _load(session, _message({"type": 1, "id": 6, "components": [select]}, _text("Kept")))

    assert [node.kind for node in session.components] == [ComponentKind.TEXT_DISPLAY]
    assert t(LANGUAGE, "info.load.unsupported", count=1) in (notice or "")


async def test_a_container_keeps_its_colour_spoiler_and_children() -> None:
    session = container_session()
    box = {"type": 17, "id": 8, "accent_color": 0x5865F2, "spoiler": True, "components": [_text("Inside"), _separator()]}

    await _load(session, _message(box))

    (container,) = session.components
    assert container.kind is ComponentKind.CONTAINER and container.accent_colour is not None and container.spoiler is True
    assert [child.kind for child in container.children] == [ComponentKind.TEXT_DISPLAY, ComponentKind.SEPARATOR]


async def test_what_cannot_be_part_of_a_container_is_dropped_and_counted() -> None:
    session = container_session()
    file = {"type": 13, "id": 9, "file": {"url": "attachment://a.txt"}}
    inner = {"type": 17, "id": 10, "components": [_text("Nested")]}
    box = {"type": 17, "id": 8, "components": [_text("Inside"), file, inner]}

    _, notice = await _load(session, _message(box))

    assert [child.content for child in session.components[0].children] == ["Inside"]
    assert t(LANGUAGE, "info.load.unsupported", count=2) in (notice or "")  # a file, and a container within a container


async def test_a_message_of_nothing_that_can_be_taken_over_is_refused() -> None:
    session = container_session()
    before = list(session.components)

    fatal, notice = await _load(session, _message({"type": 13, "id": 9, "file": {"url": "attachment://a.txt"}}))

    assert fatal == t(LANGUAGE, "errors.load_no_supported") and notice is None
    assert session.components == before


# ------------------------------------------------------------------ own messages, copies and too much


async def test_a_message_of_the_bot_that_is_taken_over_whole_is_edited_in_place() -> None:
    session = container_session()
    message = _message(_text("Hello"))

    fatal, notice = await _load(session, message)

    assert (fatal, notice) == (None, None)
    assert session.edit_mode is True and session.target_message is message  # type: ignore[comparison-overlap]


async def test_the_stored_buttons_of_an_own_message_are_looked_up_but_not_those_of_others(stored: AsyncMock) -> None:
    await _load(container_session(), _message(_text("Hello"), author_id=BOT_ID))
    stored.assert_awaited_once_with(321)

    stored.reset_mock()
    await _load(container_session(), _message(_text("Hello"), author_id=1234))
    stored.assert_not_awaited()


async def test_a_message_of_somebody_else_is_only_copied_and_its_buttons_are_not_stored_ones() -> None:
    session = container_session()
    session.library.loaded_db_ids.add(5)

    await _load(session, _message(_text("Hello"), author_id=1234))

    assert session.edit_mode is False and session.target_message is None
    assert session.library.loaded_db_ids == set()  # a copy must not touch the stored buttons of the original


async def test_a_message_with_parts_that_cannot_be_taken_over_is_only_copied_even_if_it_is_the_bots() -> None:
    session = container_session()
    select = {"type": 3, "id": 7, "custom_id": "foreign", "options": [{"label": "A", "value": "a"}]}

    _, notice = await _load(session, _message({"type": 1, "id": 6, "components": [select]}, _text("Kept")))

    assert session.edit_mode is False
    assert notice == "\n".join([t(LANGUAGE, "info.load.unsupported", count=1), t(LANGUAGE, "info.load.copy_only")])


async def test_what_is_beyond_the_budget_of_the_builder_is_cut_off_in_order() -> None:
    session = container_session()
    texts = [_text(f"Text {number}") for number in range(MAX_USER_COMPONENTS + 7)]

    _, notice = await _load(session, _message(*texts))

    assert (
        len(session.components) == MAX_USER_COMPONENTS
        and session.components[-1].content == f"Text {MAX_USER_COMPONENTS - 1}"
    )
    assert session.edit_mode is False  # saving over the original would delete what was cut
    assert notice is not None and t(LANGUAGE, "info.load.copy_only") in notice
    assert (
        t(
            LANGUAGE,
            "info.load.truncated",
            original=MAX_USER_COMPONENTS + 7,
            max=MAX_USER_COMPONENTS,
            kept=MAX_USER_COMPONENTS,
        )
        in notice
    )
