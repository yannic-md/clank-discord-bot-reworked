from discord import Interaction, Member, StageChannel, TextChannel, Thread, VoiceChannel
from discord.app_commands import (
    Choice,
    allowed_installs,
    autocomplete,
    checks,
    choices,
    command,
    default_permissions,
    describe,
    guild_only,
    rename,
)
from discord.ext.commands import AutoShardedBot, Cog

from core.discord_api.limits import MAX_SELECT_ITEMS
from core.discord_api.perms import perms_send_message
from core.enums.language import SupportedLanguage
from core.i18n.discord_translator import cmd
from core.i18n.resolve import get_language as get_language  # exported on purpose: the tests change it here
from features.misc.builder.library.core import filters, service
from features.misc.builder.library.core.filters import LibraryFilter
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateKey
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.ui.actions import open_action
from features.misc.builder.library.ui.screen import present, presenter
from features.misc.builder.library.ui.session import COMMAND_ACTIONS, LibrarySession, TemplateAction
from features.misc.builder.library.ui.template_screens import load_catalog, requester_of


def _choice_name(language: SupportedLanguage, entry: LibraryEntry) -> str:
    """How a template is named in a list of suggestions: its name, and what tells it from another of that name."""
    kind, scope = lt(language, f"kind.{entry.kind.value}"), lt(language, f"scope.{entry.scope.value}")
    return f"{entry.icon} {entry.name} · {kind} · {scope}"[:100]


async def template_suggestions(interaction: Interaction, current: str) -> list[Choice[str]]:
    """The templates whose name contains what was typed - from all of them, not only the first 25."""
    assert isinstance(interaction.user, Member)
    language = await get_language(interaction)
    catalog = await service.load_catalog(Requester.of(interaction.user))
    found = filters.select_entries(catalog.entries, LibraryFilter(query=current))
    return [Choice(name=_choice_name(language, entry), value=entry.key.encode()) for entry in found[:MAX_SELECT_ITEMS]]


async def find_entry(session: LibrarySession, text: str) -> LibraryEntry | LibraryError:
    """The template a parameter names - a suggestion (`e:12`) or, typed by hand, its name - or why it names none."""
    requester = requester_of(session)
    key = TemplateKey.decode(text)
    if key is not None:
        found = await service.get_entry(requester, key)
        return found if not isinstance(found, LibraryError) else LibraryError.NOT_FOUND

    catalog = session.catalog or await load_catalog(session)
    matches = [entry for entry in catalog.entries if entry.name.casefold() == text.strip().casefold()]
    if len(matches) > 1:
        return LibraryError.AMBIGUOUS
    return matches[0] if matches else LibraryError.NOT_FOUND


class TemplateCommands(Cog):
    """Cog providing the `/templates` slash command."""

    def __init__(self, client: AutoShardedBot) -> None:
        """Store the bot client."""
        self.client: AutoShardedBot = client

    @command(name=cmd("commands.templates.name"), description=cmd("commands.templates.description"))
    @rename(
        action=cmd("commands.templates.parameters.action.name"),
        template=cmd("commands.templates.parameters.template.name"),
    )
    @describe(
        action=cmd("commands.templates.parameters.action.description"),
        template=cmd("commands.templates.parameters.template.description"),
    )
    @choices(
        action=[
            Choice(name=cmd(f"commands.templates.choices.{action.value}"), value=action.value) for action in COMMAND_ACTIONS
        ]
    )
    @autocomplete(template=template_suggestions)
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_messages=True)
    @checks.has_permissions(manage_messages=True)
    @perms_send_message
    @guild_only()
    async def templates(self, interaction: Interaction, action: str | None = None, template: str | None = None) -> None:
        """Open the template screen - with `template` chosen, and the modal of `action` open, if they are given."""
        channel = interaction.channel
        assert interaction.guild_id is not None and isinstance(interaction.user, Member)
        assert isinstance(channel, TextChannel | VoiceChannel | StageChannel | Thread)

        language = await get_language(interaction)
        session = LibrarySession(
            language=language,
            guild_id=interaction.guild_id,
            slashcmd_author_id=interaction.user.id,
            slashcmd_author=interaction.user,
            slashcmd_channel=channel,
        )
        await load_catalog(session)

        if template is not None:
            found = await find_entry(session, template)
            if isinstance(found, LibraryError):
                await present(interaction, session, edit=False, error=error_text(language, found))
                return
            session.picker.selected = found.key

        if action is None:
            await present(interaction, session, edit=False)
            return

        chosen = session.catalog.entry(session.picker.selected) if session.catalog is not None else None
        await open_action(session, interaction, TemplateAction(action), chosen, presenter(session, edit=False))


async def setup(client: AutoShardedBot) -> None:
    """Register the `TemplateCommands` cog."""
    await client.add_cog(TemplateCommands(client))
