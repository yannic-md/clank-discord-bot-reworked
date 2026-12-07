from discord import Embed, Interaction, Member, StageChannel, TextChannel, Thread, VoiceChannel
from discord.abc import GuildChannel

from core.db.repositories.container_builder.container_template_repository import ContainerTemplateRecord
from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t
from features.misc.builder.container.util.templates import nodes_from_data
from features.misc.builder.container.views.base import send_overflow_notes
from features.misc.builder.container.views.base import track_active_view as track_container_view
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import restore_rows
from features.misc.builder.embed.util.templates import template_from_record
from features.misc.builder.embed.views import EmbedBuilderGUI
from features.misc.builder.embed.views.base import track_active_view as track_embed_view
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text
from features.misc.builder.library.core.models import LibraryEntry, LibraryError
from features.misc.builder.library.core.permissions import Requester


async def open_in_builder(interaction: Interaction, language: SupportedLanguage, entry: LibraryEntry) -> None:
    """Open the embed or container builder - ephemeral, as the builders do - with the template loaded. Saving it again
    from there replaces the template."""
    member, channel = interaction.user, interaction.channel
    assert interaction.guild_id is not None and isinstance(member, Member)
    assert isinstance(channel, TextChannel | VoiceChannel | StageChannel | Thread)

    requester = Requester.of(member)
    record = await service.load_record(requester, entry.key)
    if isinstance(record, LibraryError):
        await interaction.response.send_message(error_text(language, record), ephemeral=True)
        return

    if isinstance(record, EmbedTemplateRecord):
        await _open_embed_builder(interaction, language, entry, record, member, channel)
    else:
        assert isinstance(record, ContainerTemplateRecord)
        await _open_container_builder(interaction, language, entry, record, member, channel)
    await service.mark_used(requester, entry.key)


async def _open_embed_builder(
    interaction: Interaction,
    language: SupportedLanguage,
    entry: LibraryEntry,
    record: EmbedTemplateRecord,
    member: Member,
    channel: GuildChannel | Thread,
) -> None:
    """Open the embed builder with an embed template."""
    assert interaction.guild_id is not None
    template = template_from_record(record)
    session = BuilderSession(
        guild_id=interaction.guild_id,
        slashcmd_author_id=member.id,
        slashcmd_author=member,
        slashcmd_channel=channel,
        language=language,
        content=template.content,
        embeds=[embed.copy() for embed in template.embeds] or [Embed()],
    )
    restore_rows(session, template.button_rows)
    session.active_template = entry
    session.picker.selected = entry.key

    view = EmbedBuilderGUI(session)
    track_embed_view(view)
    await interaction.response.send_message(content=view.content, embeds=view.embeds, view=view, ephemeral=True)
    view.message = await interaction.original_response()


async def _open_container_builder(
    interaction: Interaction,
    language: SupportedLanguage,
    entry: LibraryEntry,
    record: ContainerTemplateRecord,
    member: Member,
    channel: GuildChannel | Thread,
) -> None:
    """Open the container builder with a container template."""
    assert interaction.guild_id is not None
    session = ContainerBuilderSession(
        guild_id=interaction.guild_id,
        slashcmd_author_id=member.id,
        slashcmd_author=member,
        slashcmd_channel=channel,
        language=language,
    )
    nodes, dropped = nodes_from_data(session, record.components_data)
    if nodes:
        session.components = nodes
    session.active_template = entry
    session.picker.selected = entry.key

    notice = t(language, "info.templates.broken_components", count=dropped) if dropped else None
    view = MainView(session, notice=notice)
    track_container_view(view)
    await interaction.response.send_message(view=view, ephemeral=True)
    view.message = await interaction.original_response()
    await send_overflow_notes(interaction, view)
