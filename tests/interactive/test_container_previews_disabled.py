from unittest.mock import MagicMock

import discord
import pytest
from discord.ui import ActionRow, Button, Container, DynamicItem, Section, Select

from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item
from features.misc.builder.container.util.render import build_item, final_items, preview_item, preview_items
from features.misc.builder.container.views import interactive as views
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.render import final_component, preview_component
from tests.interactive.fakes import sample_author
from tests.interactive.screen_support import AnyView, only

LANGUAGE = SupportedLanguage.ENGLISH


def _session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=MagicMock(),
        language=LANGUAGE,
    )


def _message(session: ContainerBuilderSession) -> dict[str, ItemDraft]:
    """A message that has every kind of clickable element in every place a button can be: a button in a row of the
    message, a link and a dropdown in rows of a container, and a button next to the text."""
    container = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER)
    session.components.append(container)
    items = {
        "row": session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮"),
        "link": session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com"),
        "pick": session.library.new_draft(DraftKind.SELECT, placeholder="Pick"),
        "beside": session.library.new_draft(DraftKind.BUTTON, label="Beside"),
    }
    items["pick"].add_option("Red")
    items["pick"].add_option("Blue")
    assert place_item(session, items["row"], "new_row:root") is None
    assert place_item(session, items["link"], f"new_row:{container.id}") is None
    assert place_item(session, items["pick"], f"new_row:{container.id}") is None
    assert place_item(session, items["beside"], "text:1") is None
    return items


def _clickable(item: discord.ui.Item) -> list[Button | Select]:
    """Every button and dropdown inside an item - including those of a section, a row and a container."""
    found: list[Button | Select] = []
    for child in item.walk_children() if hasattr(item, "walk_children") else []:
        if isinstance(child, Button | Select):
            found.append(child)
    if isinstance(item, Button | Select):
        found.append(item)
    return found


# ------------------------------------------------------------------ the preview of one button or dropdown


@pytest.mark.parametrize("kind", ["button", "link", "select", "empty_select"])
def test_a_preview_of_any_element_is_disabled(kind: str) -> None:
    session = _session()
    draft = {
        "button": lambda: session.library.new_draft(DraftKind.BUTTON, label="Gamer"),
        "link": lambda: session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com"),
        "select": lambda: session.library.new_draft(DraftKind.SELECT, placeholder="Pick"),
        "empty_select": lambda: session.library.new_draft(DraftKind.SELECT, placeholder="Pick"),
    }[kind]()
    if kind == "select":
        draft.add_option("Red")

    preview = preview_component(draft)

    assert isinstance(preview, Button | Select) and preview.disabled


def test_a_preview_is_a_plain_button_or_dropdown_not_the_stored_kind_that_would_answer_a_click() -> None:
    session = _session()
    items = _message(session)

    for draft in items.values():
        assert type(preview_component(draft)) in (Button, Select)


def test_the_real_element_of_the_sent_message_is_not_disabled() -> None:
    session = _session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    gamer.db_id, pick.db_id = 11, 12

    for draft in (gamer, pick):
        real = final_component(draft)
        assert isinstance(real, DynamicItem) and not real.item.disabled  # the item that answers a click


# ------------------------------------------------------------------ the preview of the message


def test_every_button_and_dropdown_of_the_preview_of_the_message_is_disabled() -> None:
    session = _session()
    items = _message(session)
    nodes = list(session.components)

    shown = [clickable for item in preview_items(session, nodes) for clickable in _clickable(item)]

    labels = sorted(getattr(item, "label", None) or item.placeholder or "" for item in shown)  # type: ignore[union-attr]
    assert labels == sorted(["Gamer", "Docs", "Pick", "Beside"]) and len(shown) == len(items)
    assert all(item.disabled for item in shown)


def test_a_button_next_to_a_text_is_disabled_too() -> None:
    session = _session()
    _message(session)
    text = next(node for node in session.components if node.accessory_item_id is not None)

    item = build_item(text, session.library)

    assert isinstance(item, Section)
    accessory = item.accessory
    assert isinstance(accessory, Button) and accessory.disabled


def test_the_buttons_of_a_row_and_the_contents_of_a_container_are_disabled() -> None:
    session = _session()
    _message(session)
    row = next(node for node in session.components if node.kind is ComponentKind.ACTION_ROW)
    container = next(node for node in session.components if node.kind is ComponentKind.CONTAINER)

    built_row = build_item(row, session.library)
    built_container = build_item(container, session.library)

    assert isinstance(built_row, ActionRow) and built_row.children and all(child.disabled for child in built_row.children)  # type: ignore[attr-defined]
    assert isinstance(built_container, Container)
    assert [type(item).__name__ for item in _clickable(built_container)] == ["Button", "Select"]
    assert all(item.disabled for item in _clickable(built_container))


def test_the_sent_message_is_not_a_preview() -> None:
    session = _session()
    for draft in _message(session).values():
        draft.db_id = draft.id + 100

    built = [child for item in final_items(session, list(session.components)) for child in item.walk_children()]  # type: ignore[attr-defined]

    links = [child for child in built if isinstance(child, Button)]
    working = [child for child in built if isinstance(child, DynamicItem)]
    assert len(links) == 1 and links[0].url == "https://example.com" and not links[0].disabled
    assert len(working) == 3 and not any(child.item.disabled for child in working)


# ------------------------------------------------------------------ the screens that show it


def _previews_on(view: AnyView, labels: set[str]) -> list[Button | Select]:
    """The buttons and dropdowns of the screen that belong to the message (by their label or placeholder)."""
    found: list[Button | Select] = []
    for child in view.walk_children():
        if not isinstance(child, Button | Select):
            continue
        if str(getattr(child, "label", None) or getattr(child, "placeholder", None) or "") in labels:
            found.append(child)
    return found


def test_the_main_screen_previews_the_message_with_disabled_buttons_and_dropdowns() -> None:
    session = _session()
    _message(session)

    view = MainView(session)

    previews = _previews_on(view, {"Gamer", "Docs", "Pick", "Beside"})
    assert len(previews) == 4 and all(item.disabled for item in previews)


def test_the_controls_of_the_main_screen_still_work() -> None:
    session = _session()
    _message(session)

    view = MainView(session)

    walked = list(view.walk_children())
    enabled_buttons = [child for child in only(Button, walked) if not child.disabled]
    enabled_dropdowns = [child for child in only(Select, walked) if not child.disabled]
    assert enabled_buttons or enabled_dropdowns  # the dropdown and the buttons to send and to change the message


def test_the_screen_of_a_component_previews_it_with_disabled_buttons_and_dropdowns() -> None:
    session = _session()
    _message(session)
    session.active_selection[(None, ComponentKind.CONTAINER)] = next(
        node.id for node in session.components if node.kind is ComponentKind.CONTAINER
    )

    view = ComponentKindListView(session, kind=ComponentKind.CONTAINER, parent_id=None)

    previews = _previews_on(view, {"Docs", "Pick"})
    assert len(previews) == 2 and all(item.disabled for item in previews)


def test_a_single_component_is_wrapped_in_its_container_and_stays_disabled() -> None:
    session = _session()
    _message(session)
    container = next(node for node in session.components if node.kind is ComponentKind.CONTAINER)
    row = container.children[0]

    item = preview_item(session, row)

    assert isinstance(item, Container) and all(child.disabled for child in _clickable(item))


def test_the_rows_of_the_placement_screen_are_disabled() -> None:
    session = _session()
    items = _message(session)
    extra = session.library.new_draft(DraftKind.BUTTON, label="Extra")

    view = views.PlacementView(session, extra.id)

    previews = _previews_on(view, {"Gamer", "Docs", "Pick"})
    assert len(previews) == 3 and all(item.disabled for item in previews)
    assert items  # the three rows of the message are previewed


def test_the_element_by_the_place_button_is_disabled() -> None:
    session = _session()
    items = _message(session)
    session.active_item_id = items["row"].id

    view = views.InteractiveHubView(session)

    (preview,) = _previews_on(view, {"Gamer"})
    assert preview.disabled
