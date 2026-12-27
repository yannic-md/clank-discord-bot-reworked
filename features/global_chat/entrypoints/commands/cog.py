from discord import (
    AppCommandType,
    Interaction,
    Member,
    Message,
    StageChannel,
    TextChannel,
    Thread,
    VoiceChannel,
)
from discord.app_commands import (
    AppCommandContext,
    AppInstallationType,
    Choice,
    ContextMenu,
    Group,
    Range,
    allowed_installs,
    checks,
    choices,
    default_permissions,
    describe,
    guild_only,
    rename,
)
from discord.ext.commands import AutoShardedBot, Cog

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.discord_translator import cmd
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.team import is_global_team
from features.global_chat.config import CLOSURE_REASON_MAX_LENGTH
from features.global_chat.delivery.queue_status import OwnMessage, queue_view
from features.global_chat.entrypoints.commands.after_setup import after_setup
from features.global_chat.entrypoints.commands.closing import toggle
from features.global_chat.entrypoints.commands.custom_design import ask_custom_design
from features.global_chat.entrypoints.commands.design import CUSTOM_CHOICE, show_design
from features.global_chat.entrypoints.commands.message_finder import choices_for
from features.global_chat.entrypoints.commands.own_messages import (
    ACTION_DELETE,
    ACTION_EDIT,
    ACTION_PARAMETER,
    delete_message,
    edit_message,
)
from features.global_chat.entrypoints.commands.user_settings import show_settings
from features.global_chat.rules.rules_editor import rules_reply
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult
from features.global_chat.setup.setup_texts import setup_text


class GlobalChatCommands(Cog):
    """Cog with the slash commands of the Global-Chat (`/global-chat ...`)."""

    global_chat: Group = Group(
        name=cmd("commands.global_chat.group.name"),
        description=cmd("commands.global_chat.group.description"),
        guild_only=True,
    )

    def __init__(self, client: AutoShardedBot) -> None:
        """Store the bot client and make the two entries of the context menu of a message (see `cog_load`)."""
        self.client = client
        self.message_menus: tuple[ContextMenu, ...] = tuple(
            ContextMenu(
                name=cmd(f"commands.global_chat.context_menu.message.{key}.name"),
                callback=callback,
                allowed_contexts=AppCommandContext(guild=True, dm_channel=False, private_channel=False),
                allowed_installs=AppInstallationType(guild=True, user=False),
            )
            for key, callback in (("edit", self.edit_from_menu), ("delete", self.delete_from_menu))
        )
        # Discord allows `MAX_CONTEXT_MENU_MESSAGE_COMMANDS` of them for the whole bot: the rest of it shares that limit.

    async def cog_load(self) -> None:
        """Add the context menu entries to the command tree (a cog only brings its slash commands by itself)."""
        for menu in self.message_menus:
            self.client.tree.add_command(menu)

    async def cog_unload(self) -> None:
        """Take the context menu entries out of the command tree again."""
        for menu in self.message_menus:
            self.client.tree.remove_command(menu.name, type=AppCommandType.message)

    #
    #
    ##                                          SETUP
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.setup.name"), description=cmd("commands.global_chat.setup.description")
    )
    @rename(
        channel=cmd("commands.global_chat.setup.parameters.channel.name"),
        announce=cmd("commands.global_chat.setup.parameters.announce.name"),
    )
    @describe(
        channel=cmd("commands.global_chat.setup.parameters.channel.description"),
        announce=cmd("commands.global_chat.setup.parameters.announce.description"),
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def setup_chat(
        self,
        interaction: Interaction,
        channel: TextChannel | VoiceChannel | StageChannel | Thread | None = None,
        announce: bool = True,
    ) -> None:
        """Connect a channel with the Global-Chat, move the chat there or repair it.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            channel (TextChannel | VoiceChannel | StageChannel | Thread | None): The channel or thread to use, the
                current one by default.
            announce (bool): Whether all other servers are told about the new server (only the first time a server
                connects - a moved or repaired chat is never announced). `True` by default.
        """
        guild = interaction.guild
        assert guild is not None

        language: SupportedLanguage = await get_language(interaction)
        target = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)

        result: SetupResult = await setup_service.set_up(get_runtime(), guild, target)
        mention: str = getattr(target, "mention", "-")
        await interaction.followup.send(setup_text(language, result, mention), ephemeral=True)

        if result.outcome is SetupOutcome.DONE and result.config is not None:
            await after_setup(
                guild.name,
                target,
                result.config,
                first_time=result.first_time,
                moved=result.moved,
                announce=announce,
            )

    @global_chat.command(
        name=cmd("commands.global_chat.remove.name"), description=cmd("commands.global_chat.remove.description")
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def remove_chat(self, interaction: Interaction) -> None:
        """Disconnect the server from the Global-Chat.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
        """
        guild_id = interaction.guild_id
        assert guild_id is not None

        language: SupportedLanguage = await get_language(interaction)
        await interaction.response.defer(ephemeral=True)

        removed: bool = await setup_service.remove(get_runtime(), guild_id)
        key: str = "global_chat.setup.remove.success" if removed else "global_chat.setup.remove.not_connected"
        await interaction.followup.send(translate(language, key), ephemeral=True)

    #
    #
    ##                                          DESIGN
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.design.name"), description=cmd("commands.global_chat.design.description")
    )
    @rename(design=cmd("commands.global_chat.design.parameters.design.name"))
    @describe(design=cmd("commands.global_chat.design.parameters.design.description"))
    @choices(
        design=[
            Choice(name=cmd("commands.global_chat.design.choices.container"), value=MessageDesign.CONTAINER.value),
            Choice(name=cmd("commands.global_chat.design.choices.compact"), value=MessageDesign.CONTAINER_COMPACT.value),
            Choice(name=cmd("commands.global_chat.design.choices.classic"), value=MessageDesign.CLASSIC.value),
            Choice(
                name=cmd("commands.global_chat.design.choices.classic_compact"), value=MessageDesign.CLASSIC_COMPACT.value
            ),
            Choice(name=cmd("commands.global_chat.design.choices.plain"), value=MessageDesign.PLAIN.value),
            Choice(name=cmd("commands.global_chat.design.choices.custom"), value=CUSTOM_CHOICE),
        ]
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def choose_design(self, interaction: Interaction, design: str) -> None:
        """Look at a design for the messages of the chat (or build one) and use it for this server.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            design (str): The design to preview: a value of `MessageDesign`, or `CUSTOM_CHOICE`.
        """
        if design == CUSTOM_CHOICE:
            await ask_custom_design(interaction)
            return
        await show_design(interaction, design)

    #
    #
    ##                                          USER SETTINGS
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.settings.name"), description=cmd("commands.global_chat.settings.description")
    )
    @allowed_installs(guilds=True, users=False)
    @guild_only()
    async def user_settings(self, interaction: Interaction) -> None:
        """Choose how you appear in the Global-Chat: nickname, profile link, online status and mention messages.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
        """
        await show_settings(interaction)

    #
    #
    ##                                          RULES
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.rules.name"), description=cmd("commands.global_chat.rules.description")
    )
    @allowed_installs(guilds=True, users=False)
    @guild_only()
    async def show_rules(self, interaction: Interaction) -> None:
        """Show the rules of the Global-Chat - only to the user who asked. The Global-Team gets a button to change them.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
        """
        language: SupportedLanguage = await get_language(interaction)
        editable: bool = isinstance(interaction.user, Member) and is_global_team(interaction.user)
        reply = rules_reply(get_runtime().rules, language, editable=editable)
        await interaction.response.send_message(**reply, ephemeral=True)

    #
    #
    ##                                          QUEUE
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.queue.name"), description=cmd("commands.global_chat.queue.description")
    )
    @allowed_installs(guilds=True, users=False)
    @guild_only()
    async def show_queue(self, interaction: Interaction) -> None:
        """Show how busy the Global-Chat is: what waits, how long it takes and how far the messages of the user are.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
        """
        language: SupportedLanguage = await get_language(interaction)
        runtime: GlobalChatRuntime = get_runtime()

        own: list[OwnMessage] = []
        for message_id in sorted(runtime.pipeline.pending_by_author.get(interaction.user.id, ())):
            progress = runtime.queue.progress_of(message_id)
            position = runtime.queue.position_of(message_id)
            record: MessageRecord | None = await runtime.store.message(message_id)
            if progress is not None and position is not None and record is not None:
                remaining, total = progress
                own.append(OwnMessage(record.content, position, total - remaining, total))

        view = queue_view(
            language,
            runtime.queue.snapshot(),
            own,
            messages=runtime.queue.pending_messages,
            servers=len(runtime.registry.active()),
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    #
    #
    ##                                          EDIT / DELETE OWN MESSAGES
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.message.name"), description=cmd("commands.global_chat.message.description")
    )
    @rename(
        action=cmd("commands.global_chat.message.parameters.action.name"),
        message=cmd("commands.global_chat.message.parameters.message.name"),
    )
    @describe(
        action=cmd("commands.global_chat.message.parameters.action.description"),
        message=cmd("commands.global_chat.message.parameters.message.description"),
    )
    @choices(
        action=[
            Choice(name=cmd("commands.global_chat.message.choices.edit"), value=ACTION_EDIT),
            Choice(name=cmd("commands.global_chat.message.choices.delete"), value=ACTION_DELETE),
        ]
    )
    @allowed_installs(guilds=True, users=False)
    @guild_only()
    async def manage_message(self, interaction: Interaction, action: str, message: str) -> None:
        """Edit or delete one of your own messages on all servers.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            action (str): What to do with the message: `edit` (a form with its text opens) or `delete`.
            message (str): The ID of the message (chosen from the autocomplete).
        """
        if action == ACTION_EDIT:
            await edit_message(interaction, message)
        else:
            await delete_message(interaction, message)

    # noinspection PyMethodMayBeStatic
    async def edit_from_menu(self, interaction: Interaction, message: Message) -> None:
        """Context menu of a message: edit it. Works on a copy in the Global-Chat channel; its ID is found like the ID that
        the autocomplete shows.

        Args:
            interaction (Interaction): The interaction of the context menu entry.
            message (Message): The message the entry was used on.
        """
        await edit_message(interaction, str(message.id))

    # noinspection PyMethodMayBeStatic
    async def delete_from_menu(self, interaction: Interaction, message: Message) -> None:
        """Context menu of a message: delete it on all servers.

        Args:
            interaction (Interaction): The interaction of the context menu entry.
            message (Message): The message the entry was used on.
        """
        await delete_message(interaction, str(message.id))

    # noinspection PyUnresolvedReferences
    @manage_message.autocomplete("message")
    async def message_choices(self, interaction: Interaction, current: str) -> list[Choice[str]]:
        """Offer the recent messages of the user: for an edit only those that can still be edited, otherwise (also while no
        action is chosen yet) all that can be deleted."""
        chosen: object = getattr(interaction.namespace, ACTION_PARAMETER, None)
        return await choices_for(interaction, current, editable_only=chosen == ACTION_EDIT)

    #
    #
    ##                                          OPEN / CLOSE
    #
    #

    @global_chat.command(
        name=cmd("commands.global_chat.open.name"), description=cmd("commands.global_chat.open.description")
    )
    @rename(
        time=cmd("commands.global_chat.open.parameters.time.name"),
        reason=cmd("commands.global_chat.open.parameters.reason.name"),
    )
    @describe(
        time=cmd("commands.global_chat.open.parameters.time.description"),
        reason=cmd("commands.global_chat.open.parameters.reason.description"),
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def open_chat(
        self,
        interaction: Interaction,
        time: str | None = None,
        reason: Range[str, 1, CLOSURE_REASON_MAX_LENGTH] | None = None,
    ) -> None:
        """Open the Global-Chat of the server again - at once, or at a time (it stays closed until then).

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            time (str | None): When the chat opens (`2h`, `in 2h`, `18:00`, `20.12.2026 18:00`), at once if not given.
            reason (str | None): Why it is opened (or why it stays closed until then), shown in the channel.
        """
        await toggle(interaction, opened=True, when=time, reason=reason)

    @global_chat.command(
        name=cmd("commands.global_chat.close.name"), description=cmd("commands.global_chat.close.description")
    )
    @rename(
        duration=cmd("commands.global_chat.close.parameters.duration.name"),
        reason=cmd("commands.global_chat.close.parameters.reason.name"),
    )
    @describe(
        duration=cmd("commands.global_chat.close.parameters.duration.description"),
        reason=cmd("commands.global_chat.close.parameters.reason.description"),
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def close_chat(
        self,
        interaction: Interaction,
        duration: str | None = None,
        reason: Range[str, 1, CLOSURE_REASON_MAX_LENGTH] | None = None,
    ) -> None:
        """Close the Global-Chat for the server: it neither sends nor receives until it is opened again - by an admin, or
        after `duration` by itself.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            duration (str | None): How long it stays closed (`30m`, `2h`, `1d`), until an admin opens it if not given.
            reason (str | None): Why it is closed, shown in the channel.
        """
        await toggle(interaction, opened=False, when=duration, reason=reason)


async def setup(client: AutoShardedBot) -> None:
    """Register the `GlobalChatCommands` cog."""
    await client.add_cog(GlobalChatCommands(client))
