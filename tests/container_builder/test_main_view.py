from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ui import Button, Select

from features.misc.builder.container.modals.webhook import ChannelModal
from features.misc.builder.container.models import (
    INTERACTIVE_VALUE,
    MESSAGE_CONTENT_VALUE,
    ORDER_VALUE,
    ComponentKind,
    ComponentNode,
    ContainerTemplate,
)
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.views import gui
from features.misc.builder.container.views import send as send_module
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gui import MainView, MessageContentView
from features.misc.builder.container.views.interactive import InteractiveHubView
from features.misc.builder.container.views.order import ComponentOrderView
from features.misc.builder.container.views.send import SendConfirmView
from features.misc.builder.container.views.templates import TemplatesView
from features.misc.builder.container.views.webhook import WebhookView
from tests.container_builder.conftest import session_with_channel
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    children_of,
    choose_value,
    click_button,
    shown_view,
    view_text,
)


def _buttons(view: object) -> dict[str, Button]:
    return {str(b.label): b for b in view.walk_children() if isinstance(b, Button)}  # type: ignore[attr-defined]


# ------------------------------------------------------------------ the buttons


def test_a_new_message_offers_to_send_to_set_a_sender_to_choose_a_channel_and_to_open_the_templates(
    session: ContainerBuilderSession,
) -> None:
    buttons = _buttons(MainView(session))

    assert list(buttons) == [
        ts(LANGUAGE, "buttons.send"),
        ts(LANGUAGE, "buttons.webhook"),
        ts(LANGUAGE, "buttons.channel"),
        ts(LANGUAGE, "buttons.templates"),
    ]
    assert buttons[ts(LANGUAGE, "buttons.webhook")].disabled is False


def test_a_person_who_may_not_manage_webhooks_cannot_set_a_sender() -> None:
    buttons = _buttons(MainView(session_with_channel(manage_webhooks=False)))

    assert buttons[ts(LANGUAGE, "buttons.webhook")].disabled is True


def test_the_button_for_the_channel_names_the_channel_that_was_chosen(session: ContainerBuilderSession) -> None:
    session.channel = SimpleNamespace(  # type: ignore[assignment]
        name="announcements", permissions_for=lambda member: SimpleNamespace(manage_webhooks=True)
    )

    assert "#announcements" in _buttons(MainView(session))


def test_a_message_that_is_edited_in_place_is_saved_not_sent(session: ContainerBuilderSession) -> None:
    session.edit_mode = True

    assert list(_buttons(MainView(session))) == [ts(LANGUAGE, "buttons.edit_save"), ts(LANGUAGE, "buttons.templates")]


async def test_sending_asks_for_confirmation_when_there_is_something_to_send(session: ContainerBuilderSession) -> None:
    interaction = await click_button(MainView(session), ts(LANGUAGE, "buttons.send"))

    assert isinstance(shown_view(interaction), SendConfirmView)


async def test_sending_nothing_is_refused(session: ContainerBuilderSession) -> None:
    session.components.clear()

    interaction = await click_button(MainView(session), ts(LANGUAGE, "buttons.send"))

    assert isinstance(shown_view(interaction), MainView)
    assert t(LANGUAGE, "errors.nothing_to_send") in view_text(shown_view(interaction))


async def test_the_webhook_button_opens_the_webhook_screen(session: ContainerBuilderSession) -> None:
    interaction = await click_button(MainView(session), ts(LANGUAGE, "buttons.webhook"))

    assert isinstance(shown_view(interaction), WebhookView)


async def test_the_channel_button_opens_the_modal(session: ContainerBuilderSession) -> None:
    interaction = await click_button(MainView(session), ts(LANGUAGE, "buttons.channel"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], ChannelModal)


async def test_the_templates_button_loads_the_templates_of_the_user_and_opens_their_screen(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = ContainerTemplate("Rules", "📜", [])
    loaded = AsyncMock(return_value=[template])
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(gui, "load_user_templates", loaded)

    interaction = await click_button(MainView(session), ts(LANGUAGE, "buttons.templates"))

    loaded.assert_awaited_once_with(session.slashcmd_author_id)
    assert session.templates == [template] and isinstance(shown_view(interaction), TemplatesView)


async def test_the_save_button_hands_over_to_the_saving_of_the_message(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.edit_mode = True
    save = AsyncMock()
    monkeypatch.setattr(send_module, "save_message_changes", save)
    view = MainView(session)

    interaction = await click_button(view, ts(LANGUAGE, "buttons.edit_save"))

    save.assert_awaited_once_with(interaction, session, view)


def test_a_notice_and_an_error_are_shown_above_the_controls(session: ContainerBuilderSession) -> None:
    text = view_text(MainView(session, error="Oops", notice="Mind this"))

    assert "Oops" in text and "Mind this" in text


# ------------------------------------------------------------------ the dropdown


def _options(view: AnyView) -> list[str]:
    (select,) = children_of(view, Select)
    return [option.value for option in select.options]


def test_the_dropdown_offers_containers_the_content_of_the_message_the_buttons_and_the_order(
    session: ContainerBuilderSession,
) -> None:
    assert _options(MainView(session)) == [
        ComponentKind.CONTAINER.value,
        MESSAGE_CONTENT_VALUE,
        INTERACTIVE_VALUE,
        ORDER_VALUE,
    ]


@pytest.mark.parametrize(
    ("value", "screen"),
    [
        (MESSAGE_CONTENT_VALUE, MessageContentView),
        (ORDER_VALUE, ComponentOrderView),
        (INTERACTIVE_VALUE, InteractiveHubView),
        (ComponentKind.CONTAINER.value, ComponentKindListView),
    ],
)
async def test_each_entry_of_the_dropdown_opens_its_screen(
    session: ContainerBuilderSession, value: str, screen: type
) -> None:
    session.active_item_id = 3
    (select,) = children_of(MainView(session), Select)

    interaction = await choose_value(select, value)

    assert isinstance(shown_view(interaction), screen)
    if value == INTERACTIVE_VALUE:
        assert session.active_item_id is None  # the screen opens on its overview


# ------------------------------------------------------------------ the components of the message itself


async def test_the_screen_of_the_message_content_leads_back(session: ContainerBuilderSession) -> None:
    interaction = await click_button(MessageContentView(session), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MainView)


def test_the_order_of_the_content_can_only_be_changed_with_two_or_more_components(session: ContainerBuilderSession) -> None:
    order = t(LANGUAGE, "buttons.order")
    assert _buttons(MessageContentView(session))[order].disabled is True  # the seeded text alone

    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Two"))
    assert _buttons(MessageContentView(session))[order].disabled is False


async def test_the_order_button_opens_the_order_of_the_content(session: ContainerBuilderSession) -> None:
    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Two"))

    interaction = await click_button(MessageContentView(session), t(LANGUAGE, "buttons.order"))

    view = shown_view(interaction)
    assert isinstance(view, ComponentOrderView) and view.content_only is True


async def test_each_kind_of_component_that_can_sit_in_the_message_opens_its_list(session: ContainerBuilderSession) -> None:
    view = MessageContentView(session)
    (select,) = children_of(view, Select)

    interaction = await choose_value(select, ComponentKind.SEPARATOR.value)

    shown = shown_view(interaction)
    assert isinstance(shown, ComponentKindListView) and shown.kind is ComponentKind.SEPARATOR
    assert [option.value for option in select.options] == [
        kind.value for kind in (ComponentKind.TEXT_DISPLAY, ComponentKind.MEDIA_GALLERY, ComponentKind.SEPARATOR)
    ]
