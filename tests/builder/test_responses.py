from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Embed, InteractionResponseType
from discord.ui import View

from features.misc.builder.responses import edit_screen, tell_privately, was_deferred
from tests.interactive.screen_support import make_interaction


def _deferred() -> MagicMock:
    interaction = make_interaction()
    interaction.response.type = InteractionResponseType.deferred_message_update
    interaction.edit_original_response = AsyncMock()
    return interaction


def test_only_an_interaction_that_was_deferred_counts_as_deferred() -> None:
    assert was_deferred(_deferred()) is True
    assert was_deferred(make_interaction()) is False  # (not answered yet)

    answered = make_interaction()
    answered.response.type = InteractionResponseType.message_update
    assert was_deferred(answered) is False


async def test_the_screen_is_changed_by_answering_the_interaction() -> None:
    interaction, view, embeds = make_interaction(), View(), [Embed()]

    await edit_screen(interaction, view=view, content="Hello", embeds=embeds)

    interaction.response.edit_message.assert_awaited_once_with(view=view, content="Hello", embeds=embeds)


async def test_what_is_not_given_stays_as_it_is() -> None:
    interaction, view = make_interaction(), View()

    await edit_screen(interaction, view=view)

    interaction.response.edit_message.assert_awaited_once_with(view=view)


async def test_after_a_deferral_the_screen_is_changed_by_editing_the_response() -> None:
    interaction, view = _deferred(), View()

    await edit_screen(interaction, view=view, content=None)

    interaction.edit_original_response.assert_awaited_once_with(view=view, content=None)
    interaction.response.edit_message.assert_not_awaited()


@pytest.mark.parametrize("deferred", [False, True])
async def test_a_private_message_is_the_answer_or_a_follow_up(deferred: bool) -> None:
    interaction = _deferred() if deferred else make_interaction()

    await tell_privately(interaction, "Too much text")

    if deferred:
        interaction.followup.send.assert_awaited_once_with("Too much text", ephemeral=True)
        interaction.response.send_message.assert_not_awaited()
    else:
        interaction.response.send_message.assert_awaited_once_with("Too much text", ephemeral=True)
        interaction.followup.send.assert_not_awaited()
