from unittest.mock import AsyncMock

from discord.ui import Button, Select

from features.misc.builder.container.models import INTERACTIVE_VALUE, ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.templates import node_to_data, nodes_from_data
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.session import HandOver
from tests.container_builder.conftest import session_with_channel
from tests.interactive.screen_support import click_button, container_session, shown_view, view_text


def _hand_over(*, problem: str | None = None) -> HandOver:
    return HandOver(label="Set it", back_label="Go back", on_set=AsyncMock(return_value=problem), on_back=AsyncMock())


def _session(hand_over: HandOver | None = None) -> ContainerBuilderSession:
    session = session_with_channel()
    session.hand_over = hand_over
    return session


def _labels(view: MainView) -> list[str]:
    return [str(button.label) for button in view.walk_children() if isinstance(button, Button)]


def test_a_builder_that_hands_its_message_over_sets_it_instead_of_sending_it_and_has_no_webhook_and_no_channel() -> None:
    view = MainView(_session(_hand_over()))

    labels = _labels(view)
    assert labels[:2] == ["Go back", "Set it"]  # the way back is the first button
    assert len(labels) == 3  # and the templates: nothing else
    assert "Webhook" not in labels


def test_what_is_handed_over_has_no_buttons_and_no_dropdowns_to_edit() -> None:
    handing = MainView(_session(_hand_over()))
    sending = MainView(_session())

    def values(view: MainView) -> list[str]:
        return [option.value for select in view.walk_children() if isinstance(select, Select) for option in select.options]

    assert INTERACTIVE_VALUE not in values(handing)
    assert INTERACTIVE_VALUE in values(sending)
    assert len(values(handing)) == len(values(sending)) - 1


async def test_the_set_button_hands_the_message_over_and_ends_the_builder() -> None:
    hand_over = _hand_over()
    view = MainView(_session(hand_over))

    interaction = await click_button(view, "Set it")

    payload: MessagePayload = hand_over.on_set.await_args.args[1]  # type: ignore[attr-defined]
    assert hand_over.on_set.await_args.args[0] is interaction  # type: ignore[attr-defined]
    assert payload.kind is PayloadKind.CONTAINER
    assert [node["kind"] for node in payload.data] == ["text_display"]  # the text every new message starts with
    interaction.response.edit_message.assert_not_awaited()
    assert view.is_finished()


async def test_the_set_button_hands_over_what_is_in_the_message_only() -> None:
    session = _session(_hand_over())
    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER))  # empty: nothing to show
    hand_over = session.hand_over
    assert hand_over is not None

    await click_button(MainView(session), "Set it")

    assert [node["kind"] for node in hand_over.on_set.await_args.args[1].data] == ["text_display"]  # type: ignore[attr-defined]


async def test_a_problem_with_the_message_is_shown_in_the_builder_which_stays_open() -> None:
    view = MainView(_session(_hand_over(problem="This is empty.")))

    interaction = await click_button(view, "Set it")

    shown = shown_view(interaction)
    assert "This is empty." in view_text(shown)
    assert not shown.is_finished()


async def test_the_back_button_leaves_the_builder() -> None:
    hand_over = _hand_over()
    view = MainView(_session(hand_over))

    interaction = await click_button(view, "Go back")

    hand_over.on_back.assert_awaited_once_with(interaction)  # type: ignore[attr-defined]
    assert view.is_finished()


async def test_the_buttons_and_dropdowns_of_a_stored_message_are_left_out_when_it_is_handed_over() -> None:
    stored = container_session()
    button = stored.library.new_draft(DraftKind.BUTTON, label="Gamer")
    row = ComponentNode(id=stored.new_id(), kind=ComponentKind.ACTION_ROW, item_ids=[button.id])
    text = ComponentNode(id=stored.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Hello", accessory_item_id=button.id)
    data = [node_to_data(node, stored.library) for node in (row, text)]

    handing = _session(_hand_over())
    nodes, dropped = nodes_from_data(handing, data)

    assert dropped == 2
    assert [(node.kind, node.item_ids, node.accessory_item_id) for node in nodes] == [
        (ComponentKind.ACTION_ROW, [], None),  # (an empty row is not part of a message)
        (ComponentKind.TEXT_DISPLAY, [], None),
    ]
    assert handing.library.items == {}

    kept, dropped = nodes_from_data(container_session(), data)
    assert dropped == 0
    assert [node.accessory_item_id is not None or bool(node.item_ids) for node in kept] == [True, True]
