from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any

from discord import (
    ButtonStyle,
    ChannelType,
    Colour,
    Interaction,
    RadioGroupOption,
    SelectDefaultValue,
    SelectDefaultValueType,
    SeparatorSpacing,
    TextStyle,
)
from discord.ui import (
    ActionRow,
    Button,
    ChannelSelect,
    Container,
    Label,
    LayoutView,
    Modal,
    RadioGroup,
    Separator,
    TextDisplay,
    TextInput,
)

from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.channel.closure import closure_text
from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    CLOSURE_MAX_DAYS,
    CLOSURE_REASON_MAX_LENGTH,
    MENU_ACCENT_COLOUR,
    MENU_TIMEOUT_SECONDS,
)
from features.global_chat.entrypoints.commands.design_choice.custom_design import ask_design
from features.global_chat.entrypoints.commands.design_choice.design import design_name
from features.global_chat.entrypoints.commands.navigation import back_button, notice_box, screen_button
from features.global_chat.entrypoints.commands.server_setup.after_setup import after_setup
from features.global_chat.entrypoints.commands.server_setup.closing import toggle
from features.global_chat.entrypoints.commands.server_setup.profile_menu import open_profile
from features.global_chat.runtime import get_runtime
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult
from features.global_chat.setup.setup_texts import setup_text
from features.misc.builder.interactive.editor.screens.controls import Callback

CHAT_CHANNEL_TYPES: list[ChannelType] = [  # where a Global-Chat can run (see `is_chat_channel`)
    ChannelType.text,
    ChannelType.news,
    ChannelType.voice,
    ChannelType.stage_voice,
    ChannelType.public_thread,
    ChannelType.private_thread,
    ChannelType.news_thread,
]
WHEN_MAX_LENGTH: int = 40  # "20.12.2026 18:00" and "morgen 18:00" are far shorter


class AdminAction(StrEnum):
    """What an admin can do with `/global-chat-setup` - also the values of its action, offered in this order."""

    CONNECT = "connect"
    PROFILE = "profile"
    DESIGN = "design"
    OPEN = "open"
    CLOSE = "close"
    DISCONNECT = "disconnect"


def _text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    return translate(language, f"global_chat.setup_menu.{key}", **variables)


async def run_admin(interaction: Interaction, action: AdminAction | None = None) -> None:
    """Answer the command: with the overview, or with what the chosen action asks for."""
    language: SupportedLanguage = await get_language(interaction)
    if action is None:
        assert interaction.guild_id is not None
        await interaction.response.send_message(view=AdminView(language, interaction.guild_id), ephemeral=True)
        return
    await start_action(interaction, language, action, menu=False)


async def start_action(interaction: Interaction, language: SupportedLanguage, action: AdminAction, *, menu: bool) -> None:
    """Begin an action: open the window that asks what it needs, or the question before a disconnect.

    `menu` - a button of the overview started it (the overview then shows the result).
    """
    assert interaction.guild_id is not None
    config: GuildConfig | None = get_runtime().registry.get(interaction.guild_id)

    match action:
        case AdminAction.CONNECT:
            channel_id: int | None = config.channel_id if config is not None else interaction.channel_id
            await interaction.response.send_modal(ConnectModal(language, channel_id, menu=menu))
        case AdminAction.DESIGN:
            await ask_design(interaction)  # (it says so itself if the server is not connected)
        case AdminAction.DISCONNECT if config is None:
            text: str = translate(language, "global_chat.setup.remove.not_connected")
            await interaction.response.send_message(text, ephemeral=True)
        case AdminAction.DISCONNECT:
            question = DisconnectView(language, menu=menu)
            if menu:
                await interaction.response.edit_message(view=question)
            else:
                await interaction.response.send_message(view=question, ephemeral=True)
        case _ if config is None:
            await interaction.response.send_message(translate(language, "global_chat.setup.not_connected"), ephemeral=True)
        case AdminAction.PROFILE:
            await open_profile(interaction, language, on_back=_overview(language) if menu else None)
        case _:
            await interaction.response.send_modal(ClosureModal(language, opened=action is AdminAction.OPEN, menu=menu))


def _overview(language: SupportedLanguage) -> Callback:
    """What a button does that leads back to the overview."""

    async def press(interaction: Interaction) -> None:
        assert interaction.guild_id is not None
        await interaction.response.edit_message(view=AdminView(language, interaction.guild_id))

    return press


def _starter(language: SupportedLanguage, action: AdminAction) -> Callback:
    """What a button of the overview does that starts `action`."""

    async def press(interaction: Interaction) -> None:
        await start_action(interaction, language, action, menu=True)

    return press


async def connect_channel(
    interaction: Interaction, language: SupportedLanguage, channel: object, *, announce: bool, menu: bool
) -> None:
    """Connect `channel` with the Global-Chat, move the chat there or repair it, and tell the admin how it went.

    `announce` - whether all other servers are told about the new server (only the first time a server connects - a moved
    or repaired chat is never announced).
    """
    guild = interaction.guild
    assert guild is not None
    if menu:  # it takes a moment: the overview says so right away, and nothing else can be started meanwhile
        busy: str = _text(language, "connect.busy", channel=getattr(channel, "mention", "-"))
        await interaction.response.edit_message(view=AdminView(language, guild.id, busy=busy))
    else:
        await interaction.response.defer(ephemeral=True, thinking=True)

    told: bool = False
    try:
        target: object = await setup_service.resolve_channel(guild, channel)
        result: SetupResult = await setup_service.set_up(get_runtime(), guild, target)
        answer: str = setup_text(language, result, getattr(target, "mention", "-"))
        if menu:
            done: bool = result.outcome is SetupOutcome.DONE
            await interaction.edit_original_response(view=AdminView(language, guild.id, notice=answer, done=done))
        else:
            await interaction.followup.send(answer, ephemeral=True)
        told = True
    finally:
        if menu and not told:  # something went wrong: the buttons must not stay off
            failed: str = _text(language, "connect.failed")
            await interaction.edit_original_response(view=AdminView(language, guild.id, notice=failed))

    if result.outcome is SetupOutcome.DONE and result.config is not None:
        await after_setup(
            guild.name, target, result.config, first_time=result.first_time, moved=result.moved, announce=announce
        )


class AdminView(LayoutView):
    """What `/global-chat-setup` shows without an action: how the chat of the server is set up and the buttons that change
    it."""

    def __init__(
        self,
        language: SupportedLanguage,
        guild_id: int,
        *,
        notice: str | None = None,
        done: bool = False,
        busy: str | None = None,
    ) -> None:
        """Show the chat of the server `guild_id` as it is now; `notice` says what just happened and `done` whether it was
        carried out (its box is green then, else orange). `busy` says what is being worked on right now: it gets a box of
        its own and every button is off."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        config: GuildConfig | None = get_runtime().registry.get(guild_id)
        closed: bool = config is not None and config.status is GuildStatus.CLOSED

        container: Container = Container(accent_colour=Colour(MENU_ACCENT_COLOUR))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        container.add_item(TextDisplay(_state(language, config)))
        container.add_item(Separator(spacing=SeparatorSpacing.large))

        connect = screen_button(
            _text(language, "buttons.connect" if config is None else "buttons.change"),
            _starter(language, AdminAction.CONNECT),
            emoji="🔌",
            style=ButtonStyle.success if config is None else ButtonStyle.blurple,  # green invites to get started
        )
        profile = screen_button(
            _text(language, "buttons.profile"),
            _starter(language, AdminAction.PROFILE),
            emoji="🖌️",
            disabled=config is None,
        )
        design = screen_button(
            _text(language, "buttons.design"),
            _starter(language, AdminAction.DESIGN),
            emoji="🎨",
            disabled=config is None,
        )
        switch = screen_button(
            _text(language, "buttons.open" if closed else "buttons.close"),
            _starter(language, AdminAction.OPEN if closed else AdminAction.CLOSE),
            emoji="🔓" if closed else "🔒",
            style=ButtonStyle.success if closed else ButtonStyle.danger,
            disabled=config is None,
        )
        disconnect = screen_button(
            _text(language, "buttons.disconnect"),
            _starter(language, AdminAction.DISCONNECT),
            emoji="⛓️",
            style=ButtonStyle.danger,
            disabled=config is None,
        )
        chat: tuple[Button[Any], ...] = (connect, switch, disconnect)
        looks: tuple[Button[Any], ...] = (profile, design)  # how the server shows up - in a row below the rest
        if busy:
            for button in (*chat, *looks):
                button.disabled = True
        container.add_item(ActionRow(*chat))
        container.add_item(ActionRow(*looks))
        self.add_item(container)
        if notice:
            self.add_item(notice_box(notice, done=done))
        if busy:
            self.add_item(Container(TextDisplay(busy), accent_colour=Colour.blurple()))


def _notice_view(text: str, *, done: bool = False) -> LayoutView:
    """A message that says what happened and nothing else."""
    view: LayoutView = LayoutView(timeout=None)
    view.add_item(notice_box(text, done=done))
    return view


def _state(language: SupportedLanguage, config: GuildConfig | None) -> str:
    """The channel, the state and the design of the chat of a server."""
    if config is None:
        return _text(language, "not_connected")

    state: str = config.status.value
    if config.status is GuildStatus.CLOSED and config.closed_until is not None:
        state = "closed_until"
    lines: list[str] = [
        _text(language, "channel", channel=f"<#{config.channel_id}>"),
        closure_text(
            language, f"global_chat.setup_menu.state.{state}", until=config.closed_until, reason=config.closed_reason
        ),
        _text(language, "design", name=design_name(language, config.design)),
    ]
    if config.thread_locked:
        lines.append(translate(language, "global_chat.setup.thread_locked_note"))
    return "\n".join(lines)


class DisconnectView(LayoutView):
    """The question before a server is disconnected.

    The first button is the way out, the second one disconnects. Asked from the overview (`menu`), the way out leads back
    there and the overview shows the result. Asked by the command itself, there is no overview to go back to: the button
    cancels, and the message shows the result only.
    """

    def __init__(self, language: SupportedLanguage, *, menu: bool) -> None:
        """Ask in `language`."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.menu: bool = menu

        confirm = screen_button(_text(language, "disconnect.confirm"), self._confirm, emoji="⛓️", style=ButtonStyle.danger)
        decline = (
            back_button(language, _overview(language))
            if menu
            else screen_button(_text(language, "disconnect.cancel"), self._cancel, emoji="✖️")
        )
        container: Container = Container(accent_colour=Colour.orange())
        container.add_item(TextDisplay(_text(language, "disconnect.question")))
        container.add_item(ActionRow(decline, confirm))
        self.add_item(container)

    async def _confirm(self, interaction: Interaction) -> None:
        """Disconnect the server and tell how it went."""
        guild_id = interaction.guild_id
        assert guild_id is not None
        await interaction.response.defer()

        removed: bool = await setup_service.remove(get_runtime(), guild_id)
        key: str = "global_chat.setup.remove.success" if removed else "global_chat.setup.remove.not_connected"
        notice: str = translate(self.language, key)
        view: LayoutView = (
            AdminView(self.language, guild_id, notice=notice, done=removed)
            if self.menu
            else _notice_view(notice, done=removed)
        )
        await interaction.edit_original_response(view=view)

    async def _cancel(self, interaction: Interaction) -> None:
        """Leave the server connected."""
        await interaction.response.edit_message(view=_notice_view(_text(self.language, "disconnect.cancelled")))


class ConnectModal(Modal):
    """The window that asks which channel the chat runs in."""

    def __init__(self, language: SupportedLanguage, channel_id: int | None, *, menu: bool) -> None:
        """`channel_id` is chosen at first (the channel of the chat, else the one the admin is in). Whoever clears the
        choice sees the grey placeholder."""
        super().__init__(title=_text(language, "connect.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.menu: bool = menu

        chosen: list[SelectDefaultValue] = (
            [] if channel_id is None else [SelectDefaultValue(id=channel_id, type=SelectDefaultValueType.channel)]
        )
        self.channel_input: ChannelSelect = ChannelSelect(
            channel_types=CHAT_CHANNEL_TYPES,
            default_values=chosen,
            placeholder=_text(language, "connect.channel.placeholder"),
        )
        self.announce_input: RadioGroup = RadioGroup(
            options=[
                RadioGroupOption(label=_text(language, "connect.announce.yes"), value="yes", default=True),
                RadioGroupOption(label=_text(language, "connect.announce.no"), value="no"),
            ]
        )
        self.add_item(
            Label(
                text=_text(language, "connect.channel.label"),
                description=_text(language, "connect.channel.description"),
                component=self.channel_input,
            )
        )
        self.add_item(
            Label(
                text=_text(language, "connect.announce.label"),
                description=_text(language, "connect.announce.description"),
                component=self.announce_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Connect the chosen channel."""
        await connect_channel(
            interaction,
            self.language,
            self.channel_input.values[0],
            announce=self.announce_input.value != "no",
            menu=self.menu,
        )


class ClosureModal(Modal):
    """The window that closes or opens the chat: for how long (or when), and why."""

    def __init__(self, language: SupportedLanguage, *, opened: bool, menu: bool) -> None:
        """`opened` - it opens the chat, else it closes it."""
        kind: str = "open" if opened else "close"
        super().__init__(title=_text(language, f"{kind}.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.opened: bool = opened
        self.menu: bool = menu

        self.when_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=WHEN_MAX_LENGTH,
            placeholder=_text(language, f"{kind}.when.placeholder"),
        )
        self.reason_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=CLOSURE_REASON_MAX_LENGTH,
            placeholder=_text(language, f"{kind}.reason.placeholder"),
        )
        for key, component in (("when", self.when_input), ("reason", self.reason_input)):
            self.add_item(
                Label(
                    text=_text(language, f"{kind}.{key}.label"),
                    description=_text(language, f"{kind}.{key}.description", limit=CLOSURE_MAX_DAYS),
                    component=component,
                )
            )

    async def on_submit(self, interaction: Interaction) -> None:
        """Open or close the chat with what was typed."""
        await toggle(
            interaction,
            opened=self.opened,
            when=self.when_input.value.strip() or None,
            reason=self.reason_input.value.strip() or None,
            answer=self._in_menu(interaction) if self.menu else None,
        )

    def _in_menu(self, interaction: Interaction) -> Callable[[str], Awaitable[None]]:
        """An answer that shows the overview again, with `text` below it."""
        assert interaction.guild_id is not None
        guild_id: int = interaction.guild_id
        before: GuildConfig | None = get_runtime().registry.get(guild_id)

        async def answer(text: str) -> None:
            done: bool = get_runtime().registry.get(guild_id) != before
            await interaction.response.edit_message(view=AdminView(self.language, guild_id, notice=text, done=done))

        return answer
