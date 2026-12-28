from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Colour, SeparatorSpacing
from discord.app_commands import Command
from discord.ui import Button, Container, Separator, TextDisplay

from core.db.repositories.global_chat.user_repository import UserSettings, UserToggle
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.ids import utc_now
from features.global_chat.common.nicknames import NicknameProblem
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.entrypoints.commands import user_settings as module
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.member_menu import MenuPage, show_menu
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import make_runtime

GERMAN = SupportedLanguage.GERMAN
CHANGE, RESET, LINK, STATUS, DMS = range(5)
"""The buttons of the settings, in their order."""


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    return runtime


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.settings.{key}", **variables)


def _shown(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _buttons(view: Any) -> list[Button[Any]]:
    found: list[Button[Any]] = []
    for item in view.walk_children():
        if isinstance(item, Button):
            found.append(item)
    return found


def _notice_colour(view: Any) -> Colour | int | None:
    """The colour of the box below the settings that says what happened."""
    boxes = [item for item in view.children if isinstance(item, Container)]
    return boxes[-1].accent_colour


async def _open() -> Any:
    interaction = admin_interaction()
    await show_menu(interaction, MenuPage.SETTINGS)
    return last_await(interaction.response.send_message).kwargs["view"]


async def _press(view: Any, button: int) -> MagicMock:
    interaction = admin_interaction()
    await _buttons(view)[button].callback(interaction)
    return interaction


def _shown_again(interaction: MagicMock) -> Any:
    """The settings that replaced the ones of the button that was pressed."""
    return last_await(interaction.response.edit_message).kwargs["view"]


async def _submit(view: Any, name: str) -> MagicMock:
    """Press "change nickname" and send the window with `name`."""
    asked = await _press(view, CHANGE)
    modal = last_await(asked.response.send_modal).args[0]
    modal.name_input._value = name  # what Discord sends back
    interaction = admin_interaction()
    await modal.on_submit(interaction)
    return interaction


async def test_the_command_shows_the_settings_to_the_user_alone(runtime: Any) -> None:
    interaction = admin_interaction()
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat))

    await command.callback(GlobalChatCommands(MagicMock()), interaction, "settings")  # type: ignore[arg-type]

    sent = last_await(interaction.response.send_message).kwargs
    view = sent["view"]
    assert sent["ephemeral"] is True and isinstance(view, module.SettingsView)
    assert _text("name", name="Alice") in _shown(view) and _text("name_discord") in _shown(view)
    assert [button.label for button in _buttons(view)] == [
        _text("change"),
        _text("reset"),
        _text("on"),
        _text("on"),
        _text("on"),
    ]  # no way back: the command jumped here, the user did not come from the overview
    assert [button.disabled for button in _buttons(view)] == [False, True, False, False, False]
    assert runtime.preferences.of(5) == UserSettings(5)
    assert view.timeout == 900  # (a quarter of an hour, not only a few minutes)


async def test_the_name_in_its_code_box_stands_as_it_is(runtime: Any) -> None:
    runtime.preferences.settings[5] = UserSettings(5, nickname="_A*B [x] `y`_")

    view = await _open()

    # (only a backtick would end the box)
    assert _text("name", name="_A*B [x] 'y'_") in _shown(view)


@pytest.mark.usefixtures("runtime")
async def test_the_parts_of_the_menu_stand_far_apart() -> None:
    view = await _open()

    spacings = [item.spacing for item in view.walk_children() if isinstance(item, Separator)]

    assert spacings == [SeparatorSpacing.large, SeparatorSpacing.large]


@pytest.mark.parametrize(
    ("button", "toggle"),
    [(LINK, UserToggle.PROFILE_LINK), (STATUS, UserToggle.STATUS_AVATAR), (DMS, UserToggle.MENTION_DM)],
)
@pytest.mark.usefixtures("runtime")
async def test_a_switch_is_stored_and_shown(settings_db: SimpleNamespace, button: int, toggle: UserToggle) -> None:
    view = await _open()

    pressed = await _press(view, button)

    settings_db.set_user_toggle.assert_awaited_once_with(5, toggle, False)
    after = _shown_again(pressed)
    assert _buttons(after)[button].label == _text("off") and _buttons(after)[button].style is ButtonStyle.danger

    back = await _press(after, button)
    assert _buttons(_shown_again(back))[button].style is ButtonStyle.success


@pytest.mark.parametrize("button", [RESET, LINK])
async def test_a_change_that_cannot_be_stored_is_told(runtime: Any, settings_db: SimpleNamespace, button: int) -> None:
    runtime.preferences.settings[5] = UserSettings(5, nickname="Nick")
    settings_db.set_user_toggle.side_effect = RuntimeError("database down")
    settings_db.reset_user_nickname.side_effect = RuntimeError("database down")

    pressed = await _press(await _open(), button)

    pressed.response.send_message.assert_awaited_once_with(_text("failed"), ephemeral=True)
    pressed.response.edit_message.assert_not_awaited()
    assert runtime.preferences.of(5) == UserSettings(5, nickname="Nick")


async def test_a_nickname_is_typed_into_a_window_and_shown_at_once(runtime: Any, settings_db: SimpleNamespace) -> None:
    view = await _open()

    sent = await _submit(view, "Anna")

    assert settings_db.set_user_nickname.await_count == 1
    after = _shown_again(sent)
    assert _text("name", name="Anna") in _shown(after) and _text("name_nickname") in _shown(after)
    assert _text("saved") in _shown(after) and _notice_colour(after) == Colour.green()
    change, reset = _buttons(after)[CHANGE], _buttons(after)[RESET]
    assert change.disabled and not reset.disabled and "<t:" in _shown(after)  # (the next one has to wait)
    assert runtime.preferences.of(5).nickname == "Anna"


@pytest.mark.usefixtures("settings_db")
async def test_the_window_starts_with_the_nickname_the_user_has(runtime: Any) -> None:
    runtime.preferences.settings[5] = UserSettings(5, nickname="Nick")

    asked = await _press(await _open(), CHANGE)

    modal = last_await(asked.response.send_modal).args[0]
    assert isinstance(modal, module.NicknameModal) and modal.name_input.default == "Nick"
    assert (modal.name_input.min_length, modal.name_input.max_length) == (2, 32)


@pytest.mark.usefixtures("runtime")
async def test_a_name_that_is_refused_is_explained_on_the_settings(settings_db: SimpleNamespace) -> None:
    sent = await _submit(await _open(), "Admin")

    refused = _shown_again(sent)
    assert _text("problem.reserved") in _shown(refused) and _notice_colour(refused) == Colour.orange()
    settings_db.set_user_nickname.assert_not_awaited()


@pytest.mark.usefixtures("runtime")
async def test_a_nickname_that_cannot_be_stored_is_told(settings_db: SimpleNamespace) -> None:
    settings_db.set_user_nickname.side_effect = RuntimeError("database down")

    sent = await _submit(await _open(), "Anna")

    sent.response.send_message.assert_awaited_once_with(_text("failed"), ephemeral=True)
    sent.response.edit_message.assert_not_awaited()


async def test_a_reset_shows_the_discord_name_again(runtime: Any, settings_db: SimpleNamespace) -> None:
    runtime.preferences.settings[5] = UserSettings(5, nickname="Nick", nickname_changed_at=utc_now())

    pressed = await _press(await _open(), RESET)

    settings_db.reset_user_nickname.assert_awaited_once_with(5)
    after = _shown_again(pressed)
    assert _text("name", name="Alice") in _shown(after) and _text("reset_done") in _shown(after)
    assert _notice_colour(after) == Colour.green()
    assert _buttons(after)[CHANGE].disabled  # (resetting does not shorten the wait)


async def test_a_locked_nickname_cannot_be_touched(runtime: Any, settings_db: SimpleNamespace) -> None:
    before = await _open()
    runtime.preferences.settings[5] = UserSettings(5, nickname="Team Choice", nickname_locked=True)

    view = await _open()
    assert _text("name_locked") in _shown(view)
    assert _buttons(view)[CHANGE].disabled and _buttons(view)[RESET].disabled

    pressed = await _press(before, RESET)  # (a button from before the team locked it)
    refused = _shown_again(pressed)
    assert _text("problem.locked") in _shown(refused) and _notice_colour(refused) == Colour.orange()
    settings_db.reset_user_nickname.assert_not_awaited()


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("problem", list(NicknameProblem))
def test_every_problem_is_explained_in_every_language(problem: NicknameProblem, language: SupportedLanguage) -> None:
    text = module.problem_text(language, problem, UserPreferences(), 5)

    assert text.startswith("›") and "{" not in text and "global_chat" not in text
