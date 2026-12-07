from typing import Protocol

from discord import ButtonStyle, Interaction

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.editor.screens.controls import Callback, button
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry
from features.misc.builder.library.ui.picker import TemplatePicker
from features.misc.builder.library.ui.template_screens import TemplateSession, delete_chosen, toggle_favourite


class ShowAgain(Protocol):
    """Shows the template screen again - with an error and a warning, if there are any."""

    async def __call__(self, interaction: Interaction, *, error: str | None = None, warning: str | None = None) -> None: ...


def delete_callback(session: TemplateSession, show_again: ShowAgain) -> Callback:
    """What pressing "delete" does: delete the chosen template - after the warning, if places still use it."""

    async def on_delete(interaction: Interaction) -> None:
        outcome = await delete_chosen(session)
        await show_again(interaction, error=outcome.error, warning=outcome.warning)

    return on_delete


def favourite_callback(session: TemplateSession, show_again: ShowAgain) -> Callback:
    """What pressing the star does: make the chosen template a favourite, or take it out of the favourites."""

    async def on_favourite(interaction: Interaction) -> None:
        await show_again(interaction, error=await toggle_favourite(session))

    return on_favourite


def action_row(
    labels: tuple[str, str, str],
    callbacks: tuple[Callback, Callback, Callback],
    *,
    chosen: LibraryEntry | None,
) -> list[Control]:
    """The first row: back, save and delete - the last one only while a template is chosen. `labels` and `callbacks` are
    in that order."""
    back, save, delete = labels
    on_back, on_save, on_delete = callbacks
    return [
        button("back", on_back, label=back, style=ButtonStyle.gray, emoji="◀️"),
        button("save", on_save, label=save, style=ButtonStyle.green, emoji="✅"),
        button("delete", on_delete, label=delete, style=ButtonStyle.red, emoji="🗑️", disabled=chosen is None),
    ]


def tools_row(
    language: SupportedLanguage, picker: TemplatePicker, chosen: LibraryEntry | None, *, on_favourite: Callback
) -> list[Control]:
    """The second row: the search, the favourite star of the chosen template and - if there are several - the pages."""
    search = picker.search_control()
    favourite = button(
        "favourite",
        on_favourite,
        label=lt(language, "buttons.unfavourite" if chosen is not None and chosen.favourite else "buttons.favourite"),
        style=ButtonStyle.gray,
        emoji="⭐",
        disabled=chosen is None,
    )
    return [*([search] if search is not None else []), favourite, *picker.page_controls()]
