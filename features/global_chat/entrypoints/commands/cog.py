from discord import AppCommandType, Interaction, Message
from discord.app_commands import (
    AppCommandContext,
    AppInstallationType,
    Choice,
    ContextMenu,
    allowed_installs,
    checks,
    choices,
    command,
    default_permissions,
    describe,
    guild_only,
    rename,
)
from discord.ext.commands import AutoShardedBot, Cog

from core.i18n.discord_translator import cmd
from features.global_chat.entrypoints.commands.member.member_menu import PAGE_EMOJIS, MenuPage, show_menu
from features.global_chat.entrypoints.commands.sent_messages.own_messages import delete_message, edit_message
from features.global_chat.entrypoints.commands.server_setup.admin_menu import AdminAction, run_admin


class GlobalChatCommands(Cog):
    """Cog with the commands of the Global-Chat: `/global-chat` for everybody, `/global-chat-setup` for the admins, and the
    two entries of the context menu of a message."""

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

    @command(name=cmd("commands.global_chat.name"), description=cmd("commands.global_chat.description"))
    @rename(action=cmd("commands.global_chat.parameters.action.name"))
    @describe(action=cmd("commands.global_chat.parameters.action.description"))
    @choices(
        action=[
            Choice(name=cmd(f"commands.global_chat.parameters.action.choices.{page.value}"), value=page.value)
            for page in PAGE_EMOJIS
        ]
    )
    @allowed_installs(guilds=True, users=False)
    @guild_only()
    async def global_chat(self, interaction: Interaction, action: str | None = None) -> None:
        """Settings, queue, rules, the own messages, the level and the ranks.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            action (str | None): The value of a `MenuPage` to jump to; without it the overview is shown.
        """
        await show_menu(interaction, MenuPage(action) if action else None)

    @command(name=cmd("commands.global_chat_setup.name"), description=cmd("commands.global_chat_setup.description"))
    @rename(action=cmd("commands.global_chat_setup.parameters.action.name"))
    @describe(action=cmd("commands.global_chat_setup.parameters.action.description"))
    @choices(
        action=[
            Choice(name=cmd(f"commands.global_chat_setup.parameters.action.choices.{action.value}"), value=action.value)
            for action in AdminAction
        ]
    )
    @allowed_installs(guilds=True, users=False)
    @default_permissions(manage_guild=True)
    @checks.has_permissions(manage_guild=True)
    @guild_only()
    async def global_chat_setup(self, interaction: Interaction, action: str | None = None) -> None:
        """Connect, disconnect, design, open and close the Global-Chat of the server.

        Args:
            interaction (Interaction): The interaction of the slash command invocation.
            action (str | None): The value of an `AdminAction` to start; without it the overview is shown.
        """
        await run_admin(interaction, AdminAction(action) if action else None)

    #
    #
    ##                                          CONTEXT MENU
    #
    #

    # noinspection PyMethodMayBeStatic
    async def edit_from_menu(self, interaction: Interaction, message: Message) -> None:
        """Context menu of a message: edit it. Works on a copy in the Global-Chat channel; its ID is found like the ID that
        the list of messages shows.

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


async def setup(client: AutoShardedBot) -> None:
    """Register the `GlobalChatCommands` cog."""
    await client.add_cog(GlobalChatCommands(client))
