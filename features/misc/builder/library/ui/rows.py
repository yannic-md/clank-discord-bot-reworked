from collections.abc import Awaitable, Callable
from typing import Protocol

from discord import ButtonStyle, Interaction

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.editor.screens.controls import Callback, button
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry
from features.misc.builder.library.ui.dialogs.modals import After, ImportModal
from features.misc.builder.library.ui.picker import TemplatePicker
from features.misc.builder.library.ui.template_screens import (
    TemplateSession,
    delete_chosen,
    export_chosen,
    reload_catalog,
    toggle_favourite,
)


class ShowAgain(Protocol):
    """Shows the template screen again - with an error and a warning, if there are any."""

    async def __call__(self, interaction: Interaction, *, error: str | None = None, warning: str | None = None) -> None: ...


class ShowAfter(Protocol):
    """Shows the template screen again once a modal is done: with the text for what was done, or the one for what went
    wrong - each of them there is none of, if the other one is."""

    async def __call__(self, interaction: Interaction, notice: str | None, error: str | None, /) -> None: ...


class AskOverwrite(Protocol):
    """Asks, where the template screen was, whether the template `name` is to be replaced: the first callback replaces it,
    the second one leaves it as it is."""

    async def __call__(self, interaction: Interaction, name: str, on_confirm: Callback, on_cancel: Callback, /) -> None: ...


class BuilderAfter:
    """What the modals of the library call when they are done - on the template screen of a builder. It is the counterpart
    of what the template screen of the library does: it loads the templates again (the modal may have changed them) and
    shows the screen of the builder - or, before a template is replaced, asks."""

    def __init__(self, session: TemplateSession, show: ShowAfter, overwrite: AskOverwrite) -> None:
        """`show` puts the screen of the builder on the message, `overwrite` the question before a template is replaced."""
        self.session = session
        self.show = show
        self.overwrite = overwrite

    async def __call__(self, interaction: Interaction, notice: str | None, error: str | None, /) -> None:
        """Show the screen again, with what the modal came to."""
        await reload_catalog(self.session)
        await self.show(interaction, notice, error)

    async def ask(
        self, interaction: Interaction, name: str, replace: Callable[[Interaction, After], Awaitable[None]], /
    ) -> None:
        """Ask whether the template `name` is to be replaced. If it is, `replace` runs - and the screen follows, as it does
        after any modal; if not, the screen is shown as it was."""

        async def on_confirm(answer: Interaction) -> None:
            """Go on and replace the template."""
            await replace(answer, self)

        async def on_cancel(answer: Interaction) -> None:
            """Leave the template as it is, and show the screen."""
            await self(answer, None, None)

        await self.overwrite(interaction, name, on_confirm, on_cancel)


def import_callback(session: TemplateSession, kind: PayloadKind, show: ShowAfter, overwrite: AskOverwrite) -> Callback:
    """What pressing "import" does: ask for a file made by "export" - the screen of the builder (which lists the templates
    of this `kind`) shows what came of it."""

    async def on_import(interaction: Interaction) -> None:
        await interaction.response.send_modal(ImportModal(session, BuilderAfter(session, show, overwrite), listed=kind))

    return on_import


def export_callback(session: TemplateSession, show_again: ShowAgain) -> Callback:
    """What pressing "export" does: send the chosen template as a file - or show the screen again with the reason it was
    not."""

    async def on_export(interaction: Interaction) -> None:
        problem = await export_chosen(interaction, session)
        if problem is not None:
            await show_again(interaction, error=problem)

    return on_export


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
    language: SupportedLanguage,
    labels: tuple[str, str, str],
    callbacks: tuple[Callback, Callback, Callback],
    *,
    chosen: LibraryEntry | None,
    on_import: Callback,
    on_export: Callback,
) -> list[Control]:
    """The first row: back, save and delete (turned off while no template is chosen) - and, like on the screen of the
    library, import while no template is chosen and export once one is. `labels` and `callbacks` are in the order of the
    first three (the last one has the texts of the library: `language`)."""
    back, save, delete = labels
    on_back, on_save, on_delete = callbacks
    controls = [
        button("back", on_back, label=back, style=ButtonStyle.gray, emoji="◀️"),
        button("save", on_save, label=save, style=ButtonStyle.green, emoji="✅"),
        button("delete", on_delete, label=delete, style=ButtonStyle.red, emoji="🗑️", disabled=chosen is None),
    ]
    if chosen is None:
        controls.append(
            button("import", on_import, label=lt(language, "buttons.import"), style=ButtonStyle.gray, emoji="📥")
        )
    else:
        controls.append(
            button("export", on_export, label=lt(language, "buttons.export"), style=ButtonStyle.gray, emoji="📤")
        )
    return controls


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
