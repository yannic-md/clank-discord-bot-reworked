from unittest.mock import AsyncMock

from discord import Embed
from discord.ui import Button, Select

from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import restore_rows, rows_to_data
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.session import HandOver
from tests.embed_builder.conftest import session_with_channel
from tests.interactive.screen_support import click_button, embed_session, shown_view


def _hand_over(*, problem: str | None = None) -> HandOver:
    return HandOver(label="Set it", back_label="Go back", on_set=AsyncMock(return_value=problem), on_back=AsyncMock())


def _session(hand_over: HandOver | None = None) -> BuilderSession:
    session = session_with_channel()
    session.hand_over = hand_over
    session.content = "Hello"
    session.embeds = [Embed(title="First"), Embed()]  # (the second is still empty)
    return session


def _labels(view: EmbedBuilderGUI) -> list[str]:
    labels: list[str] = []
    for button in view.children:
        if isinstance(button, Button) and button.row == 0:
            labels.append(str(button.label))
    return labels


def test_a_builder_that_hands_its_message_over_sets_it_instead_of_sending_it_and_has_no_webhook_and_no_channel() -> None:
    labels = _labels(EmbedBuilderGUI(_session(_hand_over())))

    assert labels[:2] == ["Go back", "Set it"]  # the way back is the first button
    assert len(labels) == 3  # and the templates: nothing else


def test_what_is_handed_over_has_no_buttons_and_no_dropdowns_to_edit() -> None:
    def values(view: EmbedBuilderGUI) -> list[str]:
        return [option.value for select in view.children if isinstance(select, Select) for option in select.options]

    session = _session(_hand_over())
    placed = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    session.button_rows = [[placed.id]]  # (the information of what the message has is not shown either)
    handing = EmbedBuilderGUI(session)
    sending = EmbedBuilderGUI(_session())

    assert "embed_buttons" not in values(handing)
    assert "embed_buttons" in values(sending)
    assert not any(isinstance(button, Button) and button.disabled and button.row == 3 for button in handing.children)


async def test_the_set_button_hands_the_message_over_and_ends_the_builder() -> None:
    hand_over = _hand_over()
    view = EmbedBuilderGUI(_session(hand_over))

    interaction = await click_button(view, "Set it")

    payload: MessagePayload = hand_over.on_set.await_args.args[1]  # type: ignore[attr-defined]
    assert hand_over.on_set.await_args.args[0] is interaction  # type: ignore[attr-defined]
    assert (payload.kind, payload.text) == (PayloadKind.EMBED, "Hello")
    assert [embed["title"] for embed in payload.data] == ["First"]  # the empty embed is no part of the message
    interaction.response.edit_message.assert_not_awaited()
    assert view.is_finished()


async def test_a_problem_with_the_message_is_shown_below_it_and_the_builder_stays_open() -> None:
    view = EmbedBuilderGUI(_session(_hand_over(problem="This is empty.")))

    interaction = await click_button(view, "Set it")

    embeds = interaction.response.edit_message.await_args.kwargs["embeds"]
    assert [embed.description for embed in embeds][-1] == "This is empty."
    assert not view.is_finished()


async def test_the_back_button_leaves_the_builder() -> None:
    hand_over = _hand_over()
    view = EmbedBuilderGUI(_session(hand_over))

    interaction = await click_button(view, "Go back")

    hand_over.on_back.assert_awaited_once_with(interaction)  # type: ignore[attr-defined]
    assert view.is_finished()


def test_the_buttons_of_a_stored_message_are_left_out_when_it_is_handed_over() -> None:
    stored = embed_session()
    button = stored.library.new_draft(DraftKind.BUTTON, label="Gamer")
    stored.button_rows = [[button.id]]
    rows = rows_to_data(stored)

    handing = _session(_hand_over())
    assert restore_rows(handing, rows) == 1
    assert handing.button_rows == []

    sending = _session()
    assert restore_rows(sending, rows) == 0
    assert len(sending.button_rows) == 1


async def test_the_normal_builder_still_sends() -> None:
    view = EmbedBuilderGUI(_session())

    interaction = await click_button(view, "Send")

    assert shown_view(interaction) is not view  # the screen that asks for a confirmation
