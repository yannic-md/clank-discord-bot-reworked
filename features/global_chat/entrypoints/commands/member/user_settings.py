import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from logging import Logger
from typing import Any

from discord import ButtonStyle, Colour, Interaction, Member, SelectOption, SeparatorSpacing, TextStyle, User
from discord.ui import (
    ActionRow,
    Button,
    Container,
    Label,
    LayoutView,
    Modal,
    Section,
    Select,
    Separator,
    TextDisplay,
    TextInput,
)

from core.db.repositories.global_chat.user_repository import UserSettings, UserToggle
from core.discord_api.limits import MAX_DISPLAY_NAME
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import code_span
from features.global_chat.common.nicknames import NicknameProblem
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.config import (
    MENU_ACCENT_COLOUR,
    MESSAGE_COLOUR_LEVEL,
    MESSAGE_COLOURS,
    NICKNAME_MIN_LENGTH,
    RANK_NAME_LEVEL,
    RANK_NAME_MAX_LENGTH,
    SETTINGS_TIMEOUT_SECONDS,
)
from features.global_chat.entrypoints.commands.navigation import back_button
from features.global_chat.levels.ranks import may_colour_messages, may_name_rank, rank_name_of
from features.misc.builder.interactive.editor.screens.controls import Callback

logger: Logger = logging.getLogger("discord")

_RANK_COLOUR: str = "rank"  # the choice that takes no colour of one's own


@dataclass(frozen=True, slots=True)
class _Switch:
    """A setting that is on or off."""

    toggle: UserToggle
    enabled: bool


def _text(language: SupportedLanguage, key: str, **variables: Any) -> str:
    """A text of the settings."""
    return translate(language, f"global_chat.settings.{key}", **variables)


def _moment(when: datetime) -> str:
    """A time (UTC, as stored) as Discord shows it to everybody in their own time."""
    return f"<t:{int(when.replace(tzinfo=UTC).timestamp())}:R>"


def _switches(settings: UserSettings) -> tuple[_Switch, ...]:
    """The settings that are on or off, in the order they are shown."""
    # TODO(dm-settings): the bot will get many settings for direct messages. There will probably soon be a command of its own
    #  for them, where the DMs of every module can be switched one by one and all together. The mention messages of the
    #  Global-Chat (`MENTION_DM`) move there then, or are shown there as well - the value stays in `UserPreferences`.
    return (
        _Switch(UserToggle.PROFILE_LINK, settings.profile_link),
        _Switch(UserToggle.STATUS_AVATAR, settings.status_avatar),
        _Switch(UserToggle.MENTION_DM, settings.mention_dm),
    )


def rank_problem_text(language: SupportedLanguage, problem: NicknameProblem) -> str:
    """Why a rank cannot be called that, in the language of the user."""
    return _text(language, f"rank_name.problem.{problem.value}", min=NICKNAME_MIN_LENGTH, max=RANK_NAME_MAX_LENGTH)


def problem_text(language: SupportedLanguage, problem: NicknameProblem, preferences: UserPreferences, user_id: int) -> str:
    """Why a nickname cannot be chosen, in the language of the user."""
    ready: datetime | None = preferences.next_nickname_change(user_id)
    return _text(
        language,
        f"problem.{problem.value}",
        min=NICKNAME_MIN_LENGTH,
        max=MAX_DISPLAY_NAME,
        time="-" if ready is None else _moment(ready),
    )


class SettingsView(LayoutView):
    """The settings of a user: what they are, and the buttons that change them. Only the user sees it."""

    def __init__(
        self,
        language: SupportedLanguage,
        user: User | Member,
        preferences: UserPreferences,
        *,
        level: int,
        notice: str | None = None,
        done: bool = False,
        on_back: Callback | None = None,
    ) -> None:
        """Show the settings of `user` as they are now; `level` is theirs (it says what their rank lets them choose).
        `notice` says what just happened and `done` whether it was carried out (its box is green then, else orange).
        `on_back` adds the button that leads back to where they were opened."""
        super().__init__(timeout=SETTINGS_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.user: User | Member = user
        self.preferences: UserPreferences = preferences
        self.level: int = level
        self.on_back: Callback | None = on_back

        container: Container = Container(accent_colour=Colour(MENU_ACCENT_COLOUR))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_name(container)
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        for switch in _switches(preferences.of(user.id)):
            self._add_switch(container, switch)
        self._add_rank_name(container)
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_colour(container)
        self.add_item(container)
        if notice:
            self.add_item(Container(TextDisplay(notice), accent_colour=Colour.green() if done else Colour.orange()))
        if on_back is not None:
            self.add_item(ActionRow(back_button(language, on_back)))

    def _add_name(self, container: Container) -> None:
        """The name the user is shown with, and the buttons to change or reset it."""
        settings: UserSettings = self.preferences.of(self.user.id)
        ready: datetime | None = self.preferences.next_nickname_change(self.user.id)
        name: str = settings.nickname or self.user.global_name or self.user.name

        # (the texts put the name into a code span: nothing in it formats or pings there, so it stands as it is)
        lines: list[str] = [
            _text(self.language, "name", name=code_span(name)),
            _text(self.language, "name_discord" if settings.nickname is None else "name_nickname"),
        ]
        if settings.nickname_locked:
            lines.append(_text(self.language, "name_locked"))
        elif ready is not None:
            lines.append(_text(self.language, "name_wait", time=_moment(ready)))
        container.add_item(TextDisplay("\n".join(lines)))

        change: Button[Any] = Button(
            label=_text(self.language, "change"),
            style=ButtonStyle.blurple,
            emoji="✏️",
            disabled=settings.nickname_locked or ready is not None,
        )
        change.callback = self._ask_nickname  # type: ignore[method-assign]
        reset: Button[Any] = Button(
            label=_text(self.language, "reset"),
            style=ButtonStyle.gray,
            emoji="↩️",
            disabled=settings.nickname_locked or settings.nickname is None,
        )
        reset.callback = self._reset_nickname  # type: ignore[method-assign]
        container.add_item(ActionRow(change, reset))

    def _add_switch(self, container: Container, switch: _Switch) -> None:
        """One setting that is on or off, with its button beside what it means."""
        button: Button[Any] = Button(
            label=_text(self.language, "on" if switch.enabled else "off"),
            style=ButtonStyle.success if switch.enabled else ButtonStyle.danger,
        )

        async def press(interaction: Interaction) -> None:
            await self._switch(interaction, switch.toggle, not switch.enabled)

        button.callback = press  # type: ignore[method-assign]
        key: str = switch.toggle.value
        text: str = f"{_text(self.language, f'{key}.title')}\n-# {_text(self.language, f'{key}.description')}"
        container.add_item(Section(TextDisplay(text), accessory=button))

    def _add_rank_name(self, container: Container) -> None:
        """What the user calls their rank, with the button that asks for another name - off, with the reason, until their
        rank has that perk."""
        unlocked: bool = may_name_rank(self.level)
        if unlocked:
            called: str | None = self.preferences.of(self.user.id).rank_name
            name: str = rank_name_of(self.level, called, self.language)
            line: str = _text(self.language, "rank_name.description", name=code_span(name))
        else:
            line = _text(self.language, "rank_name.locked", level=RANK_NAME_LEVEL)
        button: Button[Any] = Button(
            label=_text(self.language, "rank_name.button"), style=ButtonStyle.blurple, disabled=not unlocked
        )
        button.callback = self._ask_rank_name  # type: ignore[method-assign]
        text: str = f"{_text(self.language, 'rank_name.title')}\n-# {line}"
        container.add_item(Section(TextDisplay(text), accessory=button))

    async def _ask_rank_name(self, interaction: Interaction) -> None:
        """Open the window for a new name of the rank."""
        await interaction.response.send_modal(RankNameModal(self))

    def _add_colour(self, container: Container) -> None:
        """The colour of the bar beside the messages of the user - off, with the reason, until their rank has that perk."""
        unlocked: bool = may_colour_messages(self.level)
        chosen: int | None = self.preferences.of(self.user.id).message_colour if unlocked else None
        hint: str = "description" if unlocked else "locked"
        text: str = _text(self.language, f"message_colour.{hint}", level=MESSAGE_COLOUR_LEVEL)
        container.add_item(TextDisplay(f"{_text(self.language, 'message_colour.title')}\n-# {text}"))

        options: list[SelectOption] = [
            SelectOption(
                label=_text(self.language, f"message_colour.options.{_RANK_COLOUR}"),
                value=_RANK_COLOUR,
                emoji="🏅",
                default=chosen is None,
            )
        ]
        options.extend(
            SelectOption(
                label=_text(self.language, f"message_colour.options.{name}"),
                value=name,
                emoji=sign,
                default=colour == chosen,
            )
            for name, sign, colour in MESSAGE_COLOURS
        )
        picker: Select[Any] = Select(options=options, disabled=not unlocked)
        picker.callback = self._pick_colour  # type: ignore[method-assign]
        self.colour_picker: Select[Any] = picker
        container.add_item(ActionRow(picker))

    async def _pick_colour(self, interaction: Interaction) -> None:
        """Take the chosen colour for the messages of the user."""
        name: str = self.colour_picker.values[0]
        colour: int | None = next((value for key, _sign, value in MESSAGE_COLOURS if key == name), None)
        # (the screen may be older than a loss of the rank; going back to the colour of the rank is always possible)
        if colour is not None and not may_colour_messages(self.level):
            notice: str = _text(self.language, "message_colour.locked", level=MESSAGE_COLOUR_LEVEL)
            await self.show_again(interaction, notice)
            return
        # noinspection PyBroadException
        try:
            await self.preferences.set_message_colour(self.user.id, colour)
        except Exception:
            logger.exception("Could not store the message colour of user %s", self.user.id)
            await interaction.response.send_message(_text(self.language, "failed"), ephemeral=True)
            return
        key: str = "reset" if colour is None else "saved"
        await self.show_again(interaction, _text(self.language, f"message_colour.{key}"), done=True)

    async def _switch(self, interaction: Interaction, toggle: UserToggle, enabled: bool) -> None:
        """Change a setting and show the settings again."""
        # noinspection PyBroadException
        try:
            await self.preferences.set_toggle(self.user.id, toggle, enabled)
        except Exception:
            logger.exception("Could not store a setting of user %s", self.user.id)
            await interaction.response.send_message(_text(self.language, "failed"), ephemeral=True)
            return
        await self.show_again(interaction, None)

    async def _ask_nickname(self, interaction: Interaction) -> None:
        """Open the window for a new nickname."""
        await interaction.response.send_modal(NicknameModal(self))

    async def _reset_nickname(self, interaction: Interaction) -> None:
        """Show the user with their Discord name again."""
        # noinspection PyBroadException
        try:
            problem: NicknameProblem | None = await self.preferences.reset_nickname(self.user.id)
        except Exception:
            logger.exception("Could not reset the nickname of user %s", self.user.id)
            await interaction.response.send_message(_text(self.language, "failed"), ephemeral=True)
            return

        if problem is None:
            notice: str = _text(self.language, "reset_done")
        else:
            notice = problem_text(self.language, problem, self.preferences, self.user.id)
        await self.show_again(interaction, notice, done=problem is None)

    async def show_again(self, interaction: Interaction, notice: str | None, *, done: bool = False) -> None:
        """Replace the settings by how they are now."""
        self.stop()
        view = SettingsView(
            self.language, self.user, self.preferences, level=self.level, notice=notice, done=done, on_back=self.on_back
        )
        await interaction.response.edit_message(view=view)


class NicknameModal(Modal):
    """The window a new nickname is typed into."""

    def __init__(self, settings: SettingsView) -> None:
        """It starts with the nickname the user has; `settings` is shown again afterwards."""
        super().__init__(title=_text(settings.language, "modal.title"), timeout=SETTINGS_TIMEOUT_SECONDS)
        self.settings: SettingsView = settings
        self.name_input: TextInput = TextInput(
            style=TextStyle.short,
            min_length=NICKNAME_MIN_LENGTH,
            max_length=MAX_DISPLAY_NAME,
            default=settings.preferences.of(settings.user.id).nickname,
        )
        self.add_item(
            Label(
                text=_text(settings.language, "modal.label"),
                description=_text(settings.language, "modal.description"),
                component=self.name_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Take the name, or say why not."""
        settings: SettingsView = self.settings
        preferences: UserPreferences = settings.preferences
        user_id: int = settings.user.id
        # noinspection PyBroadException
        try:
            problem: NicknameProblem | None = await preferences.set_nickname(user_id, self.name_input.value)
        except Exception:
            logger.exception("Could not store the nickname of user %s", user_id)
            await interaction.response.send_message(_text(settings.language, "failed"), ephemeral=True)
            return

        if problem is None:
            notice: str = _text(settings.language, "saved")
        else:
            notice = problem_text(settings.language, problem, preferences, user_id)
        await settings.show_again(interaction, notice, done=problem is None)


class RankNameModal(Modal):
    """The window a name for the own rank is typed into; sent empty, the rank has its own name again."""

    def __init__(self, settings: SettingsView) -> None:
        """It starts with what the user calls their rank; `settings` is shown again afterwards."""
        super().__init__(title=_text(settings.language, "rank_name.modal.title"), timeout=SETTINGS_TIMEOUT_SECONDS)
        self.settings: SettingsView = settings
        self.name_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=RANK_NAME_MAX_LENGTH,
            default=settings.preferences.of(settings.user.id).rank_name,
        )
        self.add_item(
            Label(
                text=_text(settings.language, "rank_name.modal.label"),
                description=_text(settings.language, "rank_name.modal.description", max=RANK_NAME_MAX_LENGTH),
                component=self.name_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Take the name, or say why not."""
        settings: SettingsView = self.settings
        typed: str = self.name_input.value
        # (the screen may be older than a loss of the rank; going back to the name of the rank is always possible)
        if typed.strip() and not may_name_rank(settings.level):
            await settings.show_again(interaction, _text(settings.language, "rank_name.locked", level=RANK_NAME_LEVEL))
            return
        # noinspection PyBroadException
        try:
            problem: NicknameProblem | None = await settings.preferences.set_rank_name(settings.user.id, typed)
        except Exception:
            logger.exception("Could not store the rank name of user %s", settings.user.id)
            await interaction.response.send_message(_text(settings.language, "failed"), ephemeral=True)
            return

        if problem is not None:
            notice: str = rank_problem_text(settings.language, problem)
        elif settings.preferences.of(settings.user.id).rank_name is None:
            notice = _text(settings.language, "rank_name.reset")
        else:
            notice = _text(settings.language, "rank_name.saved")
        await settings.show_again(interaction, notice, done=problem is None)
