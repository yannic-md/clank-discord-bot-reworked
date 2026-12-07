from discord import Guild, Interaction
from discord.ui import Modal

from core.i18n.translator import translate
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.embed_ops import non_empty_embeds
from features.misc.builder.embed.util.placement import rows_to_data
from features.misc.builder.interactive.outgoing.template_text import embed_template_texts, saved_status, variables_notice
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text
from features.misc.builder.library.core.models import LibraryError
from features.misc.builder.library.ui.dialogs.save_form import SaveFields, SaveRequest
from features.misc.builder.library.ui.template_screens import current_catalog, reload_catalog, requester_of


class SaveTemplateModal(Modal):
    """Modal asking for a name, an emoji, a folder and the owner to save the current embeds as a template."""

    def __init__(self, session: BuilderSession) -> None:
        """Pre-fill the fields with the currently loaded template, so saving without changes replaces it (after asking)."""
        super().__init__(title=translate(session.language, "builder.modals.template.title"))
        self.session: BuilderSession = session

        # Pre-fill with the template that is currently loaded, so submitting without
        # changing the name replaces that same template (upsert on its owner and name).
        self.fields: SaveFields = SaveFields(
            self,
            session.language,
            session.catalog,
            may_edit_server=requester_of(session).manages_server,
            active=session.active_template,
        )
        self.name_input = self.fields.name_input
        self.icon_input = self.fields.icon_input

    async def _fail(self, interaction: Interaction, message: str) -> None:
        """Show the template screen again with `message` as its error."""
        from features.misc.builder.embed.views import TemplatesView, show

        await show(interaction, TemplatesView(self.session, error=message))

    async def on_submit(self, interaction: Interaction) -> None:
        """Validate the input and save the template - asking first if it would replace one of the same name."""
        from features.misc.builder.embed.views import TemplatesView, show
        from features.misc.builder.embed.views.overwrite import OverwriteView

        guild: Guild | None = interaction.guild
        assert guild is not None
        session = self.session

        read = self.fields.read(guild)
        if not isinstance(read, SaveRequest):
            await self._fail(interaction, read)
            return
        request: SaveRequest = read  # declared, so that the functions below it know it is no text either

        embeds = [dict(embed.to_dict()) for embed in non_empty_embeds(session.embeds)]
        payload = service.EmbedPayload(session.content, embeds, rows_to_data(session))

        async def save(answer: Interaction) -> None:
            """Save the template."""
            await self._save(answer, request, payload, embeds)

        async def cancel(answer: Interaction) -> None:
            """Leave the template that exists as it is."""
            await show(answer, TemplatesView(session))

        if await service.replaces_template(requester_of(session), request.scope, payload, request.name):
            await show(interaction, OverwriteView(session, request.name, on_confirm=save, on_cancel=cancel))
            return
        await save(interaction)

    async def _save(
        self,
        interaction: Interaction,
        request: SaveRequest,
        payload: service.EmbedPayload,
        embeds: list[dict[str, object]],
    ) -> None:
        """Save the template (replacing one of the same name) and show the template list."""
        from features.misc.builder.embed.views import TemplatesView, show
        from features.misc.builder.embed.views.templates import saved_status_embed

        session = self.session
        saved = await service.save_template(
            requester_of(session),
            scope=request.scope,
            name=request.name,
            icon=request.icon,
            payload=payload,
            folder_id=request.folder_id,
        )
        if isinstance(saved, LibraryError):
            await reload_catalog(session)
            await self._fail(interaction, error_text(session.language, saved))
            return

        await reload_catalog(session)
        session.active_template = current_catalog(session).entry(saved)
        session.picker.selected = saved

        confirmation: str = translate(
            session.language, "builder.embed.info.templates.saved", count=len(embeds), name=request.name
        )
        notice = variables_notice(session.language, embed_template_texts(session.content, non_empty_embeds(session.embeds)))
        status = saved_status(confirmation, notice)
        await show(interaction, TemplatesView(session, status_embed=saved_status_embed(status)))
