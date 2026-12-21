import logging

from aiohttp import ClientError
from discord import Colour, HTTPException, Interaction
from discord.ui import ActionRow, Container, TextDisplay

from core.db.repositories.container_builder.container_template_repository import ContainerTemplateRecord
from core.discord_api.limits import COMPONENT_SIZE_OVERHEAD
from core.enums.language import SupportedLanguage
from features.misc.builder.container.modals.templates import SaveTemplateModal
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.util.templates import nodes_from_data
from features.misc.builder.container.util.tree import component_media_urls, count_nodes
from features.misc.builder.container.views.base import BuilderLayoutView, info_container, show, track_active_view
from features.misc.builder.container.views.overwrite import OverwriteView
from features.misc.builder.interactive.editor.screens.controls import Callback
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.interactive.outgoing.template_text import SaveStatus
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text
from features.misc.builder.library.core.models import LibraryEntry, LibraryError
from features.misc.builder.library.ui.picker import TemplatePicker
from features.misc.builder.library.ui.rows import (
    action_row,
    delete_callback,
    export_callback,
    favourite_callback,
    import_callback,
    tools_row,
)
from features.misc.builder.library.ui.size import items_size
from features.misc.builder.library.ui.template_screens import (
    current_catalog,
    reload_catalog,
    requester_of,
)
from features.misc.builder.media_links import unreachable_image_urls
from features.misc.builder.tasks import run_in_background

logger: logging.Logger = logging.getLogger("discord")

PICKER_ROWS: int = 5
"""How many rows the template picker may take: the folders and four dropdowns of 25 templates. The screen has Discord's 40
components to spend on them, on its own boxes and on its two rows of buttons."""


def template_status_box(language: SupportedLanguage, name: str, *, count: int, dropped: int, broken_links: int) -> Container:
    """The box shown after loading a template: a green confirmation, or an orange warning if some
    components could not be rebuilt or `broken_links` media files are dead."""
    warnings: list[str] = []
    if dropped:
        warnings.append(t(language, "info.templates.broken_components", count=dropped))
    if broken_links:
        warnings.append(t(language, "info.templates.broken_links", count=broken_links))
    if warnings:
        return Container(TextDisplay("\n".join(warnings)), accent_colour=Colour.orange())

    text = t(language, "info.templates.loaded", count=count, name=name)
    return Container(TextDisplay(text), accent_colour=Colour.green())


def saved_status_box(status: SaveStatus) -> Container:
    """The box shown after saving a template: green, or orange if the template uses variables that do not exist."""
    return Container(TextDisplay(status.text), accent_colour=Colour.orange() if status.warning else Colour.green())


class TemplatesView(BuilderLayoutView):
    """Screen to save, load and delete the container templates the user can use - their own and those of the server. The
    templates are chosen with the template picker, which shows as many dropdowns as the screen has room for."""

    def __init__(
        self,
        session: ContainerBuilderSession,
        *,
        status: Container | None = None,
        error: str | None = None,
        warning: str | None = None,
    ) -> None:
        """`status` is an optional status box (e.g. after loading a template), `warning` an optional text for an orange
        box (a template that is still in use) and `error` one for a red box."""
        super().__init__()
        self.session = session
        language = session.language

        description = t(language, "info.templates.description")
        self.add_item(info_container(f"### {t(language, 'info.templates.title')}\n{description}"))

        catalog = current_catalog(session)
        chosen = catalog.entry(session.picker.selected)
        buttons = self._buttons(chosen)
        # what else the message holds: the box with the info, the first row of buttons - and the boxes that come below
        boxes = [*self.children, *(control.item for control in buttons), *([status] if status is not None else [])]
        self.picker = TemplatePicker(
            language,
            catalog,
            session.picker,
            kinds=(PayloadKind.CONTAINER,),
            max_rows=PICKER_ROWS,
            on_select=self._on_template,
            refresh=self._show_again,
            tools_row=False,  # the screen puts them in its second row
            reserved=items_size(boxes) + len(warning or "") + len(error or "") + 2 * COMPONENT_SIZE_OVERHEAD,
        )
        for controls in [buttons, self._tools(chosen), *self.picker.rows()]:
            self.add_item(ActionRow(*(control.item for control in controls)))

        if status is not None:
            self.add_status(status)
        if warning:
            self.add_status(Container(TextDisplay(warning), accent_colour=Colour.orange()))
        if error:
            self.add_error(error)

    def _buttons(self, chosen: LibraryEntry | None) -> list[Control]:
        """The first row: back, save and delete - and, like on the screen of the library, import while no template is chosen
        and export once one is."""
        language = self.session.language

        async def on_back(interaction: Interaction) -> None:
            """Go back to the main screen."""
            from features.misc.builder.container.views.gui import MainView

            await show(interaction, MainView(self.session))

        async def on_save(interaction: Interaction) -> None:
            """Open the modal to save the current components as a template."""
            await interaction.response.send_modal(SaveTemplateModal(self.session))

        labels = (
            ts(language, "buttons.back"),
            ts(language, "buttons.template_save"),
            ts(language, "buttons.template_delete"),
        )
        callbacks = (on_back, on_save, delete_callback(self.session, self._redraw))
        on_import = import_callback(self.session, PayloadKind.CONTAINER, self._show_after_modal, self._ask_overwrite)
        on_export = export_callback(self.session, self._redraw)
        return action_row(language, labels, callbacks, chosen=chosen, on_import=on_import, on_export=on_export)

    def _tools(self, chosen: LibraryEntry | None) -> list[Control]:
        """The second row: the search, the favourite star of the chosen template and - if there are several - the pages."""
        on_favourite = favourite_callback(self.session, self._redraw)
        return tools_row(self.session.language, self.picker, chosen, on_favourite=on_favourite)

    async def _redraw(self, interaction: Interaction, *, error: str | None = None, warning: str | None = None) -> None:
        """Show the screen again, with an error and a warning if there are any."""
        await show(interaction, TemplatesView(self.session, error=error, warning=warning))

    async def _show_again(self, interaction: Interaction) -> None:
        """Show the screen again, with what the picker was told."""
        await show(interaction, TemplatesView(self.session))

    async def _show_after_modal(self, interaction: Interaction, notice: str | None, error: str | None, /) -> None:
        """Show the screen again once a modal of the library (the import) is done: with a green box for what it did, or a
        red one for what went wrong."""
        status: Container | None = Container(TextDisplay(notice), accent_colour=Colour.green()) if notice else None
        await show(interaction, TemplatesView(self.session, status=status, error=error))

    async def _ask_overwrite(
        self, interaction: Interaction, name: str, on_confirm: Callback, on_cancel: Callback, /
    ) -> None:
        """Ask whether the template `name` is to be replaced by the one that was imported."""
        await show(interaction, OverwriteView(self.session, name, on_confirm=on_confirm, on_cancel=on_cancel))

    async def _on_template(self, interaction: Interaction, entry: LibraryEntry) -> None:
        """Replace the current components with the chosen template and report skipped components."""
        session = self.session
        requester = requester_of(session)
        record = await service.load_record(requester, entry.key)
        if isinstance(record, LibraryError) or not isinstance(record, ContainerTemplateRecord):
            await reload_catalog(session)  # it is gone, or no longer the user's
            problem = error_text(session.language, record if isinstance(record, LibraryError) else LibraryError.NOT_FOUND)
            await show(interaction, TemplatesView(session, error=problem))
            return

        session.library.clear()
        session.active_item_id = None
        nodes, dropped = nodes_from_data(session, record.components_data)
        session.components = nodes
        session.active_selection.clear()
        session.active_template = entry
        await service.mark_used(requester, entry.key)

        count = count_nodes(nodes)
        loaded_status = template_status_box(session.language, entry.name, count=count, dropped=dropped, broken_links=0)
        view = TemplatesView(session, status=loaded_status)
        track_active_view(view)
        await interaction.response.edit_message(view=view)
        view.message = await interaction.original_response()

        # check if uploaded media is still available - if not, warn the user
        media_urls = component_media_urls(nodes)
        if media_urls:
            run_in_background(
                _flag_unreachable_media(interaction, view, name=entry.name, count=count, dropped=dropped, urls=media_urls)
            )


async def _flag_unreachable_media(
    interaction: Interaction, origin_view: TemplatesView, *, name: str, count: int, dropped: int, urls: list[str]
) -> None:
    """Background follow-up to loading a template: probe the restored media URLs and, if any no
    longer resolve, swap the status box for a warning - but only while this exact screen is still
    the one on display (the user may have navigated on)."""
    try:
        broken = await unreachable_image_urls(urls)
        session = origin_view.session
        if not broken or session.active_view is not origin_view:
            return

        status = template_status_box(session.language, name, count=count, dropped=dropped, broken_links=len(broken))
        refreshed = TemplatesView(session, status=status)
        track_active_view(refreshed)
        await interaction.edit_original_response(view=refreshed)
        refreshed.message = await interaction.original_response()
    except HTTPException, ClientError, OSError:  # the message is gone, Discord or the network is not reachable
        logger.warning("container-builder: background media-link check failed", exc_info=True)
