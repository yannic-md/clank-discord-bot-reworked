import contextlib
from typing import Any

from discord import ButtonStyle, Colour, HTTPException, Interaction
from discord.ui import Button, Container, TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.interactive.editor.screens.controls import Callback


def screen_button(
    label: str, callback: Callback, *, emoji: str, style: ButtonStyle = ButtonStyle.secondary, disabled: bool = False
) -> Button[Any]:
    """A button of a menu that runs `callback`."""
    button: Button[Any] = Button(label=label, emoji=emoji, style=style, disabled=disabled)
    button.callback = callback  # type: ignore[method-assign,assignment]
    return button


def back_button(language: SupportedLanguage, callback: Callback) -> Button[Any]:
    """The button that leads back to the overview of a menu."""
    return screen_button(translate(language, "global_chat.menu.back"), callback, emoji="◀️")


def notice_box(text: str, *, done: bool) -> Container:
    """What just happened: green if it was carried out, else orange."""
    return Container(TextDisplay(text), accent_colour=Colour.green() if done else Colour.orange())


async def replace_screen(interaction: Interaction, reply: dict[str, Any], *, fresh: bool = False) -> None:
    """Show `reply` (the arguments of a message) in place of the message the pressed button is on.

    A screen of components is put into the message as it is. One made of embeds cannot be (a message of components never
    becomes one of embeds again): the old message is taken away and a new one is sent - also on the way back from it
    (`fresh`).
    """
    if not fresh and "embeds" not in reply:
        await interaction.response.edit_message(**reply)
        return

    await interaction.response.defer()
    with contextlib.suppress(HTTPException):
        await interaction.delete_original_response()
    await interaction.followup.send(**reply, ephemeral=True)
