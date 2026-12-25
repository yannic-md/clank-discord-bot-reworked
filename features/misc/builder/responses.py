from collections.abc import Sequence
from typing import Any

from discord import Embed, File, Interaction, InteractionResponseType
from discord.ui import LayoutView, View
from discord.utils import MISSING


def was_deferred(interaction: Interaction) -> bool:
    """Whether the interaction was answered with "the screen will change in a moment" (`defer`) - the screen is then
    changed by editing the response, not by answering the interaction."""
    return interaction.response.type is InteractionResponseType.deferred_message_update


async def edit_screen(
    interaction: Interaction,
    *,
    view: View | LayoutView,
    content: str | None = MISSING,
    embeds: Sequence[Embed] = MISSING,
    attachments: Sequence[File] = MISSING,
) -> None:
    """Replace the screen of the builder (the message the interaction came from) with `view` - by answering the interaction,
    or, if it was deferred, by editing the response. What is not given stays as it is."""
    changes: dict[str, Any] = {"view": view}
    if content is not MISSING:
        changes["content"] = content
    if embeds is not MISSING:
        changes["embeds"] = embeds
    if attachments is not MISSING:
        changes["attachments"] = attachments

    if was_deferred(interaction):
        await interaction.edit_original_response(**changes)
    else:
        await interaction.response.edit_message(**changes)


async def tell_privately(interaction: Interaction, text: str) -> None:
    """Send `text` as a message only the user sees - as the answer to the interaction, or, if it was deferred, as a
    follow-up."""
    if was_deferred(interaction):
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)
