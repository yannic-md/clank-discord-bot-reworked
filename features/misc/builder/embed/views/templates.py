import logging
from logging import Logger

from aiohttp import ClientError
from discord import Colour, Embed, HTTPException, Interaction
from discord.ui import Button

from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord
from core.i18n.translator import translate
from features.misc.builder.embed.modals import SaveTemplateModal
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import restore_rows
from features.misc.builder.embed.util.templates import EmbedTemplate, embed_image_urls, template_from_record
from features.misc.builder.embed.views.base import BuilderScreenView, show, track_active_view
from features.misc.builder.embed.views.overwrite import OverwriteView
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
from features.misc.builder.session import AnySelect
from features.misc.builder.tasks import run_in_background

logger: Logger = logging.getLogger("discord")

PICKER_ROWS: int = 3
"""How many of the five rows of a message the template picker may take: the first two are for the buttons - those that go
back, save and delete, and those that search, mark a favourite and turn the pages."""
_PREFIX: str = "embed:templates"
"""Every control of the screen carries this prefix in its `custom_id`, so that a click after a restart leaves the
preview alone (see the dead-interaction handling)."""


def saved_status_embed(status: SaveStatus) -> Embed:
    """The status shown after saving a template: green, or orange if the template uses variables that do not exist."""
    return Embed(description=status.text, colour=Colour.orange() if status.warning else Colour.green())


class TemplatesView(BuilderScreenView):
    """Screen to save, load and delete the embed templates the user can use - their own and those of the server. The
    templates are chosen with the template picker, which shows as many dropdowns as the screen has room for."""

    def __init__(
        self,
        session: BuilderSession,
        *,
        status_embed: Embed | None = None,
        error: str | None = None,
        warning: str | None = None,
    ) -> None:
        """`status_embed` is an optional status shown below the info embed (e.g. after loading a template), `warning`
        an optional text for an orange box (a template that is still in use) and `error` one for a red box."""
        super().__init__()
        self.session: BuilderSession = session
        language = session.language

        self.info_embed: Embed = Embed(
            title=translate(language, "builder.embed.info.templates.title"),
            description=translate(language, "builder.embed.info.templates.description"),
            colour=Colour.blurple(),
        )
        self.content: str | None = None
        self.embeds: list[Embed] = [self.info_embed]
        if status_embed is not None:
            self.embeds.append(status_embed)
        if warning:
            self.embeds.append(Embed(description=warning, colour=Colour.orange()))
        if error:
            self.embeds.append(Embed(description=error, colour=Colour.red()))

        catalog = current_catalog(session)
        chosen = catalog.entry(session.picker.selected)
        buttons = self._buttons(chosen)
        self.picker: TemplatePicker = TemplatePicker(
            language,
            catalog,
            session.picker,
            kinds=(PayloadKind.EMBED,),
            max_rows=PICKER_ROWS,
            on_select=self._on_template,
            refresh=self._show_again,
            tools_row=False,  # the screen puts them in its second row
            reserved=items_size(control.item for control in buttons),  # the texts are in embeds - they count otherwise
        )

        rows: list[list[Control]] = [buttons, self._tools(chosen), *self.picker.rows()]
        for number, controls in enumerate(rows):
            for control in controls:
                control.item.row = number
                if isinstance(control.item, Button | AnySelect):
                    control.item.custom_id = f"{_PREFIX}:{control.name}"
                self.add_item(control.item)

    def _buttons(self, chosen: LibraryEntry | None) -> list[Control]:
        """The first row: back, save and delete - and, like on the screen of the library, import while no template is chosen
        and export once one is."""
        language = self.session.language

        async def on_back(interaction: Interaction) -> None:
            """Go back to the main screen."""
            from features.misc.builder.embed.views.gui import EmbedBuilderGUI

            await show(interaction, EmbedBuilderGUI(self.session))

        async def on_save(interaction: Interaction) -> None:
            """Open the modal to save the current embeds as a template."""
            await interaction.response.send_modal(SaveTemplateModal(self.session))

        labels = (
            translate(language, "builder.buttons.back"),
            translate(language, "builder.buttons.template_save"),
            translate(language, "builder.buttons.template_delete"),
        )
        callbacks = (on_back, on_save, delete_callback(self.session, self._redraw))
        on_import = import_callback(self.session, PayloadKind.EMBED, self._show_after_modal, self._ask_overwrite)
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
        status = Embed(description=notice, colour=Colour.green()) if notice else None
        await show(interaction, TemplatesView(self.session, status_embed=status, error=error))

    async def _ask_overwrite(
        self, interaction: Interaction, name: str, on_confirm: Callback, on_cancel: Callback, /
    ) -> None:
        """Ask whether the template `name` is to be replaced by the one that was imported."""
        await show(interaction, OverwriteView(self.session, name, on_confirm=on_confirm, on_cancel=on_cancel))

    def _load_status_embed(self, template: EmbedTemplate, *, broken_links: int) -> Embed:
        """The embed shown after loading `template`: a green confirmation, or an orange
        warning if some embeds could not be rebuilt or `broken_links` images are dead."""
        warnings: list[str] = []
        if template.dropped_embeds:
            warnings.append(
                translate(
                    self.session.language,
                    "builder.embed.info.templates.broken_embeds",
                    count=template.dropped_embeds,
                )
            )

        if broken_links:
            warnings.append(
                translate(self.session.language, "builder.embed.info.templates.broken_links", count=broken_links)
            )

        if warnings:
            return Embed(description="\n".join(warnings), colour=Colour.orange())

        return Embed(
            description=translate(
                self.session.language,
                "builder.embed.info.templates.loaded",
                count=len(self.session.embeds),
                name=template.name,
            ),
            colour=Colour.green(),
        )

    async def _on_template(self, interaction: Interaction, entry: LibraryEntry) -> None:
        """Replace the current content and embeds with the chosen template."""
        session = self.session
        requester = requester_of(session)
        record = await service.load_record(requester, entry.key)
        if isinstance(record, LibraryError) or not isinstance(record, EmbedTemplateRecord):
            await reload_catalog(session)  # it is gone, or no longer the user's
            problem = error_text(session.language, record if isinstance(record, LibraryError) else LibraryError.NOT_FOUND)
            await show(interaction, TemplatesView(session, error=problem))
            return

        template: EmbedTemplate = template_from_record(record)
        session.content = template.content
        session.embeds = [embed.copy() for embed in template.embeds]
        restore_rows(session, template.button_rows)
        session.active_embed_index = 0
        session.active_template = entry
        await service.mark_used(requester, entry.key)

        view: TemplatesView = TemplatesView(session, status_embed=self._load_status_embed(template, broken_links=0))
        track_active_view(view)
        await interaction.response.edit_message(content=view.content, embeds=view.embeds, view=view)
        view.message = await interaction.original_response()

        # check if embed images are valid - if not, warn user
        image_urls: list[str] = embed_image_urls(session.embeds)
        if image_urls:
            run_in_background(self._flag_unreachable_images(interaction, view, template, image_urls))

    async def _flag_unreachable_images(
        self, interaction: Interaction, origin_view: TemplatesView, template: EmbedTemplate, image_urls: list[str]
    ) -> None:
        """Background follow-up to `_on_template`: probe the restored image URLs and,
        if any no longer resolve, swap the status embed for a warning - but only while
        this exact screen is still the one on display (the user may have navigated on)."""
        try:
            broken: list[str] = await unreachable_image_urls(image_urls)
            if not broken or self.session.active_view is not origin_view:
                return

            refreshed: TemplatesView = TemplatesView(
                self.session, status_embed=self._load_status_embed(template, broken_links=len(broken))
            )

            track_active_view(refreshed)
            await interaction.edit_original_response(content=refreshed.content, embeds=refreshed.embeds, view=refreshed)
            refreshed.message = await interaction.original_response()
        except HTTPException, ClientError, OSError:  # the message is gone, Discord or the network is not reachable
            logger.warning("embed-builder: background image-link check failed", exc_info=True)
