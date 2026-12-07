from discord import Interaction
from discord.ui import Modal

from features.misc.builder.container.models import ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.container.util.tree import count_nodes, non_empty_nodes
from features.misc.builder.interactive.outgoing.template_text import container_template_texts, saved_status, variables_notice
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text
from features.misc.builder.library.core.models import LibraryError
from features.misc.builder.library.ui.dialogs.save_form import SaveFields, SaveRequest
from features.misc.builder.library.ui.template_screens import current_catalog, reload_catalog, requester_of


class SaveTemplateModal(Modal):
    """Modal asking for a name, an emoji, a folder and the owner to save the current components as a template."""

    def __init__(self, session: ContainerBuilderSession) -> None:
        """Pre-fill the fields with the currently loaded template, so saving without changes replaces it (after asking)."""
        super().__init__(title=ts(session.language, "modals.template.title"))
        self.session = session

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

    async def on_submit(self, interaction: Interaction) -> None:
        """Validate the input and save the template - asking first if it would replace one of the same name."""
        from features.misc.builder.container.views.base import show
        from features.misc.builder.container.views.overwrite import OverwriteView
        from features.misc.builder.container.views.templates import TemplatesView

        session: ContainerBuilderSession = self.session
        guild = interaction.guild
        assert guild is not None

        read = self.fields.read(guild)
        if not isinstance(read, SaveRequest):
            await show(interaction, TemplatesView(session, error=read))
            return
        request: SaveRequest = read  # declared, so that the functions below it know it is no text either

        nodes: list[ComponentNode] = non_empty_nodes(session.components)
        if not nodes:
            error = t(session.language, "errors.nothing_to_save")
            await show(interaction, TemplatesView(session, error=error))
            return

        payload = service.ContainerPayload([node_to_data(node, session.library) for node in nodes])

        async def save(answer: Interaction) -> None:
            """Save the template."""
            await self._save(answer, request, payload, nodes)

        async def cancel(answer: Interaction) -> None:
            """Leave the template that exists as it is."""
            await show(answer, TemplatesView(session))

        if await service.replaces_template(requester_of(session), request.scope, payload, request.name):
            await show(interaction, OverwriteView(session, request.name, on_confirm=save, on_cancel=cancel))
            return
        await save(interaction)

    async def _save(
        self, interaction: Interaction, request: SaveRequest, payload: service.ContainerPayload, nodes: list[ComponentNode]
    ) -> None:
        """Save the template (replacing one of the same name) and show the template list."""
        from features.misc.builder.container.views.base import show
        from features.misc.builder.container.views.templates import TemplatesView, saved_status_box

        session: ContainerBuilderSession = self.session
        saved = await service.save_template(
            requester_of(session),
            scope=request.scope,
            name=request.name,
            icon=request.icon,
            payload=payload,
            folder_id=request.folder_id,
        )
        await reload_catalog(session)
        if isinstance(saved, LibraryError):
            await show(interaction, TemplatesView(session, error=error_text(session.language, saved)))
            return

        session.active_template = current_catalog(session).entry(saved)
        session.picker.selected = saved

        confirmation = t(session.language, "info.templates.saved", count=count_nodes(nodes), name=request.name)
        notice = variables_notice(session.language, container_template_texts(nodes))
        status = saved_status(confirmation, notice)
        await show(interaction, TemplatesView(session, status=saved_status_box(status)))
