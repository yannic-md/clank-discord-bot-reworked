from typing import Any
from unittest.mock import MagicMock

import discord
import pytest
from discord.ui import Button

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind
from features.misc.builder.container.session import ContainerBuilderSession

# noinspection PyProtectedMember
from features.misc.builder.container.util.message_import import _convert_component
from features.misc.builder.container.util.options import label_for
from features.misc.builder.container.util.placement import place_item
from features.misc.builder.container.util.render import StaticLayoutView, final_items
from features.misc.builder.container.util.templates import node_to_data, nodes_from_data
from features.misc.builder.container.util.tree import non_empty_nodes
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.container.views.interactive import (
    InteractiveHubView,
    ItemActionsView,
    ItemConditionsView,
    PlacementView,
)
from features.misc.builder.container.views.order import ComponentOrderView
from features.misc.builder.container.views.send import SendConfirmView
from features.misc.builder.container.views.webhook import WebhookConfirmView
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.messages import screen
from features.misc.builder.interactive.models import Action, ActionType, Condition, ConditionType
from features.misc.builder.session import WebhookSender
from tests.interactive.screen_support import component_total

MAX_COMPONENTS = 40


def _session(language: SupportedLanguage = SupportedLanguage.ENGLISH) -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=language,
    )


def _filled_session(language: SupportedLanguage = SupportedLanguage.ENGLISH) -> ContainerBuilderSession:
    """A session with a link button in a row, an interactive one next to the text, and one still unplaced."""
    session = _session(language)
    link = session.library.new_draft(DraftKind.LINK, label="Docs", emoji="📚", url="https://example.com/docs")
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮")
    gamer.config.actions.append(Action(ActionType.ROLE_TOGGLE, roles=(10, 11)))
    gamer.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))
    gamer.config.conditions.append(Condition(ConditionType.ACCOUNT_AGE, amount=7))
    session.library.new_draft(DraftKind.BUTTON, label="Later")

    assert place_item(session, link, "new_row:root") is None
    assert place_item(session, gamer, f"text:{session.components[0].id}") is None
    session.active_item_id = gamer.id
    return session


def _assert_valid(view: discord.ui.LayoutView) -> None:
    assert component_total(view) <= MAX_COMPONENTS
    assert view.to_components()


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_screen_of_the_button_editor_builds(language: SupportedLanguage) -> None:
    session = _filled_session(language)
    gamer = session.library.get(session.active_item_id or 0)
    assert gamer is not None

    views = [
        InteractiveHubView(session),
        InteractiveHubView(session, error="oops"),
        PlacementView(session, gamer.id),
        ItemActionsView(session, gamer.id),
        ItemConditionsView(session, gamer.id),
        MainView(session),
        SendConfirmView(session),
    ]
    for view in views:
        _assert_valid(view)


async def test_buttons_show_up_in_the_existing_list_and_order_screens() -> None:
    session = _filled_session()
    text = session.components[0]
    row = next(node for node in session.components if node.kind is ComponentKind.ACTION_ROW)

    assert label_for(row, 1, SupportedLanguage.ENGLISH) == "Button Row 1: 1 button"
    _assert_valid(ComponentOrderView(session, parent_id=None))
    session.active_selection[(None, ComponentKind.TEXT_DISPLAY)] = text.id
    list_view = ComponentKindListView(session, kind=ComponentKind.TEXT_DISPLAY, parent_id=None)
    _assert_valid(list_view)

    # A button next to the text takes the thumbnail's place, so the thumbnail button is switched off.
    thumbnail_buttons: list[Button[Any]] = []
    for child in list_view.walk_children():
        if isinstance(child, Button) and str(child.emoji) == "🖼️":
            thumbnail_buttons.append(child)
    assert thumbnail_buttons and all(button.disabled for button in thumbnail_buttons)


async def test_the_editor_builds_without_any_button_and_for_link_buttons() -> None:
    empty = _session()
    _assert_valid(InteractiveHubView(empty))

    session = _filled_session()
    link = session.library.ordered()[0]
    session.active_item_id = link.id
    _assert_valid(InteractiveHubView(session))


async def test_the_action_and_condition_lists_build_when_full() -> None:
    session = _filled_session()
    gamer = session.library.get(session.active_item_id or 0)
    assert gamer is not None
    gamer.config.actions[:] = [Action(ActionType.ROLE_ADD, roles=(10,))] * 5
    gamer.config.conditions[:] = [Condition(condition_type, amount=5) for condition_type in ConditionType]

    _assert_valid(ItemActionsView(session, gamer.id, active_index=4))
    _assert_valid(ItemConditionsView(session, gamer.id, active_index=6))


async def test_the_webhook_warning_builds_and_counts_the_buttons() -> None:
    session = _filled_session()

    view = WebhookConfirmView(session, WebhookSender(username="Clank"))

    _assert_valid(view)
    assert "2" in str(view.to_components())  # the interactive ones: "Gamer" and "Later"
    shown = "\n".join(child.content for child in view.walk_children() if isinstance(child, discord.ui.TextDisplay))
    assert screen(session.language, "webhook_confirm.description", count=2) in shown  # the text both builders share


async def test_a_loaded_template_does_not_keep_the_old_buttons() -> None:
    session = _filled_session()
    data = [node_to_data(node, session.library) for node in session.components]

    fresh = _session()
    nodes, dropped = nodes_from_data(fresh, data)

    assert dropped == 0
    assert sorted(draft.label or "" for draft in fresh.library.ordered()) == [
        "Docs",
        "Gamer",
    ]  # unplaced ones are not stored
    gamer = next(draft for draft in fresh.library.ordered() if draft.label == "Gamer")
    assert gamer.config.actions == [Action(ActionType.ROLE_TOGGLE, roles=(10, 11))]
    assert Condition(ConditionType.ONCE_PER_USER) in gamer.config.conditions
    assert gamer.db_id is None
    assert {node.kind for node in nodes} >= {ComponentKind.ACTION_ROW, ComponentKind.TEXT_DISPLAY}


async def test_the_sent_message_carries_the_stored_ids_of_interactive_buttons() -> None:
    session = _filled_session()
    gamer = session.library.get(session.active_item_id or 0)
    assert gamer is not None
    gamer.db_id = 4711

    view = StaticLayoutView(final_items(session, non_empty_nodes(session.components)))

    rendered = str(view.to_components())
    assert "ibtn:4711" in rendered
    assert "https://example.com/docs" in rendered


async def test_an_unstored_interactive_button_cannot_be_sent() -> None:
    session = _filled_session()

    with pytest.raises(AssertionError):
        final_items(session, non_empty_nodes(session.components))


def _component(payload: dict[str, object]) -> discord.components.Component:
    message_payload = {
        "id": "1",
        "channel_id": "2",
        "author": {"id": "3", "username": "bot", "discriminator": "0", "avatar": None},
        "content": "",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
        "flags": 32768,
        "components": [payload],
    }
    state = MagicMock(_get_guild=MagicMock(return_value=None))
    return discord.Message(state=state, channel=MagicMock(), data=message_payload).components[0]  # type: ignore[arg-type]


def _button_payload(**fields: object) -> dict[str, object]:
    return {"type": 2, "id": 1, "style": 2, "label": "x", **fields}


async def test_buttons_of_a_loaded_message_are_taken_over() -> None:
    session = _session()
    stored = InteractiveItemRecord(
        id=77,
        guild_id=1,
        creator_id=2,
        channel_id=3,
        message_id=1,
        kind="button",
        config_data=ItemConfigData.roles(10),
    )
    row = _component(
        {
            "type": 1,
            "id": 1,
            "components": [
                _button_payload(style=5, label="Docs", url="https://example.com"),
                _button_payload(style=3, label="Gamer", custom_id="ibtn:77"),
                _button_payload(label="Foreign", custom_id="someone-elses-button"),
                _button_payload(label="Gone", custom_id="ibtn:999"),
            ],
        }
    )

    node, dropped = _convert_component(session, row, nested=False, records={77: stored})

    assert node is not None and node.kind is ComponentKind.ACTION_ROW
    assert dropped == 2  # the other bot's button and the one whose stored item is gone
    docs, gamer = (session.library.get(item_id) for item_id in node.item_ids)
    assert docs is not None and docs.is_link and docs.url == "https://example.com"
    assert gamer is not None and gamer.db_id == 77 and gamer.style is discord.ButtonStyle.success
    assert gamer.config.actions == [Action(ActionType.ROLE_ADD, roles=(10,))]
    assert session.library.loaded_db_ids == {77}


async def test_a_stored_item_of_another_server_is_not_taken_over() -> None:
    session = _session()
    foreign = InteractiveItemRecord(
        id=5, guild_id=999, creator_id=2, channel_id=3, message_id=1, kind="button", config_data={}
    )
    row = _component({"type": 1, "id": 1, "components": [_button_payload(custom_id="ibtn:5")]})

    node, dropped = _convert_component(session, row, nested=False, records={5: foreign})

    assert node is None and dropped == 1
    assert session.library.items == {}


class ItemConfigData:
    """Stored configs as the database holds them."""

    @staticmethod
    def roles(*role_ids: int) -> dict[str, object]:
        return {"version": 1, "actions": [{"type": "role_add", "roles": list(role_ids)}], "conditions": []}
