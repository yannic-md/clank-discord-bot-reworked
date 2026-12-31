from datetime import timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, ChannelType, Colour, TextChannel
from discord.app_commands import Command
from discord.ui import ActionRow, Button, Container, TextDisplay

from core.enums.global_chat import GuildStatus, MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import closure_text
from features.global_chat.config import CLOSURE_MAX_DAYS, CLOSURE_REASON_MAX_LENGTH
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.design_choice.custom_design import DesignModal
from features.global_chat.entrypoints.commands.server_setup import admin_menu
from features.global_chat.entrypoints.commands.server_setup.admin_menu import (
    AdminAction,
    AdminView,
    ClosureModal,
    ConnectModal,
    DisconnectView,
    run_admin,
)
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult, ToggleOutcome
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN = SupportedLanguage.GERMAN


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    patch_commands(monkeypatch, "announce_lock", AsyncMock())
    patch_commands(monkeypatch, "announce_unlock", AsyncMock())
    return runtime


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.setup_menu.{key}", **variables)


def _shown(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _buttons(view: Any) -> list[Button[Any]]:
    return [item for item in view.walk_children() if isinstance(item, Button)]


def _rows(view: Any) -> list[ActionRow[Any]]:
    return [item for item in view.walk_children() if isinstance(item, ActionRow)]


def _button(view: Any, label: str) -> Button[Any]:
    found = [button for button in _buttons(view) if button.label == label]
    assert len(found) == 1, label
    return found[0]


def _notice(view: Any) -> tuple[str, Any]:
    """The text and the colour of the box that says what happened."""
    box = cast("Container[Any]", view.children[-1])
    return cast("TextDisplay[Any]", box.children[0]).content, box.accent_colour


async def _overview() -> AdminView:
    interaction = admin_interaction()
    await run_admin(interaction)
    sent = last_await(interaction.response.send_message).kwargs
    assert sent["ephemeral"] is True
    view = sent["view"]
    assert isinstance(view, AdminView)
    return view


async def _press(view: Any, label: str) -> MagicMock:
    interaction = admin_interaction()
    await _button(view, label).callback(interaction)
    return interaction


#
#                                       COMMAND AND OVERVIEW
#


def test_the_command_is_for_admins_only_and_offers_every_action() -> None:
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat_setup))

    assert command.name == "global-chat-setup"
    assert command.default_permissions is not None and command.default_permissions.manage_guild
    assert command.checks and command.guild_only
    (action,) = command.parameters
    assert (action.name, action.required) == ("action", False)
    assert [choice.value for choice in action.choices] == [member.value for member in AdminAction]
    # (the profile right after connecting, and what takes the chat away at the very end)
    assert [choice.value for choice in action.choices] == ["connect", "profile", "design", "open", "close", "disconnect"]


async def test_the_command_runs_the_chosen_action_or_shows_the_overview(runtime: Any) -> None:
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat_setup))
    overview, connecting = admin_interaction(), admin_interaction()

    await command.callback(GlobalChatCommands(MagicMock()), overview)  # type: ignore[arg-type]
    await command.callback(GlobalChatCommands(MagicMock()), connecting, "connect")  # type: ignore[arg-type]

    assert isinstance(last_await(overview.response.send_message).kwargs["view"], AdminView)
    assert isinstance(last_await(connecting.response.send_modal).args[0], ConnectModal)


async def test_a_server_that_is_not_connected_can_only_be_connected(runtime: Any) -> None:
    view = await _overview()

    assert _text("not_connected") in _shown(view)
    assert [(button.label, button.disabled) for button in _buttons(view)] == [
        (_text("buttons.connect"), False),
        (_text("buttons.close"), True),
        (_text("buttons.disconnect"), True),
        (_text("buttons.profile"), True),
        (_text("buttons.design"), True),
    ]
    assert _button(view, _text("buttons.connect")).style is ButtonStyle.success  # the way to get started
    assert [[cast(Button[Any], button).label for button in row.children] for row in _rows(view)] == [
        [_text("buttons.connect"), _text("buttons.close"), _text("buttons.disconnect")],
        [_text("buttons.profile"), _text("buttons.design")],  # how the server shows up - in a row of its own, below
    ]


async def test_the_overview_of_a_connected_server_names_channel_state_and_design(runtime: Any) -> None:
    connect(runtime, 1, 10, design=MessageDesign.CLASSIC)

    view = await _overview()

    shown = _shown(view)
    assert _text("channel", channel="<#10>") in shown
    assert _text("state.active") in shown
    assert _text("design", name=translate(GERMAN, "global_chat.design.names.classic")) in shown
    assert not any(button.disabled for button in _buttons(view))
    assert _button(view, _text("buttons.change")).style is ButtonStyle.blurple
    assert _button(view, _text("buttons.close")).style is ButtonStyle.danger


@pytest.mark.parametrize(
    ("until", "reason", "state"),
    [(None, None, "closed"), (NOW + timedelta(hours=1), "Maintenance", "closed_until")],
)
async def test_a_closed_chat_says_until_when_and_why_and_can_be_opened(
    runtime: Any, until: Any, reason: str | None, state: str
) -> None:
    connect(runtime, 1, 10)
    runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=until, closed_reason=reason)

    view = await _overview()

    shown = _shown(view)
    assert closure_text(GERMAN, f"global_chat.setup_menu.state.{state}", until=until, reason=reason) in shown
    assert ("`Maintenance`" in shown) is (reason is not None)
    assert _button(view, _text("buttons.open")).style is ButtonStyle.success
    assert _button(view, _text("buttons.change")).style is ButtonStyle.blurple


async def test_a_broken_chat_and_a_locked_thread_are_said(runtime: Any) -> None:
    connect(runtime, 1, 10, status=GuildStatus.BROKEN, parent=9)
    runtime.registry.set_thread_locked(1, True)

    shown = _shown(await _overview())

    assert _text("state.broken") in shown
    assert translate(GERMAN, "global_chat.setup.thread_locked_note") in shown


@pytest.mark.parametrize(
    ("label", "modal_type"),
    [("buttons.change", ConnectModal), ("buttons.design", DesignModal), ("buttons.close", ClosureModal)],
)
async def test_the_buttons_of_the_overview_ask_in_a_window(runtime: Any, label: str, modal_type: type) -> None:
    connect(runtime, 1, 10)

    pressed = await _press(await _overview(), _text(label))

    assert isinstance(last_await(pressed.response.send_modal).args[0], modal_type)


@pytest.mark.parametrize(
    ("action", "key"),
    [
        (AdminAction.DISCONNECT, "global_chat.setup.remove.not_connected"),
        (AdminAction.OPEN, "global_chat.setup.not_connected"),
        (AdminAction.CLOSE, "global_chat.setup.not_connected"),
        (AdminAction.DESIGN, "global_chat.design.not_connected"),
    ],
)
async def test_an_action_on_a_server_that_is_not_connected_only_says_so(runtime: Any, action: AdminAction, key: str) -> None:
    interaction = admin_interaction()

    await run_admin(interaction, action)

    interaction.response.send_message.assert_awaited_once_with(translate(GERMAN, key), ephemeral=True)
    interaction.response.send_modal.assert_not_awaited()


@pytest.mark.parametrize("action", [AdminAction.OPEN, AdminAction.CLOSE])
async def test_open_and_close_ask_for_the_time_and_the_reason(runtime: Any, action: AdminAction) -> None:
    connect(runtime, 1, 10)
    interaction = admin_interaction()

    await run_admin(interaction, action)

    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, ClosureModal) and modal.opened is (action is AdminAction.OPEN)
    assert modal.title == _text(f"{action.value}.title")
    assert (modal.when_input.required, modal.reason_input.required) == (False, False)
    assert modal.reason_input.max_length == CLOSURE_REASON_MAX_LENGTH
    descriptions = [child.description for child in modal.children]  # type: ignore[attr-defined]
    assert descriptions[0] == _text(f"{action.value}.when.description", limit=CLOSURE_MAX_DAYS)


#
#                                       CONNECT
#


@pytest.mark.parametrize(("connected", "expected"), [(True, 10), (False, 33)])
async def test_the_window_offers_the_channel_of_the_chat_else_the_current_one(
    runtime: Any, connected: bool, expected: int
) -> None:
    if connected:
        connect(runtime, 1, 10)
    interaction = admin_interaction()
    interaction.channel_id = 33

    await run_admin(interaction, AdminAction.CONNECT)

    modal = last_await(interaction.response.send_modal).args[0]
    assert [value.id for value in modal.channel_input.default_values] == [expected]
    assert modal.channel_input.placeholder == _text("connect.channel.placeholder")  # seen once the choice is cleared
    assert ChannelType.text in modal.channel_input.channel_types
    assert ChannelType.category not in modal.channel_input.channel_types


def test_the_window_offers_no_channel_if_none_is_known() -> None:
    assert ConnectModal(GERMAN, None, menu=False).channel_input.default_values == []


def _submit_connect(modal: ConnectModal, announce: str) -> MagicMock:
    channel = MagicMock(spec=TextChannel, mention="<#10>")
    sent_back: list[Any] = [channel]
    modal.channel_input._values = sent_back  # what Discord sends back
    modal.announce_input._value = announce
    return channel


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(("menu", "announce"), [(False, "yes"), (True, "no")])
async def test_the_chosen_channel_is_connected_and_the_admin_told(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, menu: bool, announce: str
) -> None:
    config = connect(runtime, 1, 10)
    result = SetupResult(SetupOutcome.DONE, config=config, first_time=True)
    interaction = admin_interaction()
    answered: list[int] = []  # how often the admin had an answer when the setup began

    def done(*_: Any) -> SetupResult:
        answered.append(interaction.response.defer.await_count + interaction.response.edit_message.await_count)
        return result

    set_up = AsyncMock(side_effect=done)
    monkeypatch.setattr(setup_service, "set_up", set_up)
    monkeypatch.setattr(admin_menu, "after_setup", after := AsyncMock())
    modal = ConnectModal(GERMAN, 10, menu=menu)
    channel = _submit_connect(modal, announce)

    await modal.on_submit(interaction)

    assert answered == [1]  # nobody waits for the setup without seeing anything
    if menu:
        busy = last_await(interaction.response.edit_message).kwargs["view"]
        assert _notice(busy) == (_text("connect.busy", channel="<#10>"), Colour.blurple())
        assert all(button.disabled for button in _buttons(busy))
        interaction.response.defer.assert_not_awaited()
    else:
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert last_await(set_up).args[2] is channel
    success = translate(GERMAN, "global_chat.setup.success.new", channel="<#10>")
    if menu:
        assert _notice(last_await(interaction.edit_original_response).kwargs["view"]) == (success, Colour.green())
        interaction.followup.send.assert_not_awaited()
    else:
        interaction.followup.send.assert_awaited_once_with(success, ephemeral=True)
    assert last_await(after).kwargs == {"first_time": True, "moved": False, "announce": announce == "yes"}


@pytest.mark.parametrize("menu", [False, True])
async def test_a_setup_that_breaks_does_not_leave_the_buttons_off(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, menu: bool
) -> None:
    connect(runtime, 1, 10)
    monkeypatch.setattr(setup_service, "set_up", AsyncMock(side_effect=RuntimeError("database gone")))
    modal = ConnectModal(GERMAN, 10, menu=menu)
    _submit_connect(modal, "yes")
    interaction = admin_interaction()

    with pytest.raises(RuntimeError):  # it is still logged as the error it is
        await modal.on_submit(interaction)

    interaction.followup.send.assert_not_awaited()
    if not menu:
        interaction.edit_original_response.assert_not_awaited()
        return
    shown = last_await(interaction.edit_original_response).kwargs["view"]
    assert _notice(shown) == (_text("connect.failed"), Colour.orange())
    assert not any(button.disabled for button in _buttons(shown))


# noinspection PyUnresolvedReferences
async def test_a_setup_that_fails_is_only_told(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup_service, "set_up", AsyncMock(return_value=SetupResult(SetupOutcome.WEBHOOK_FORBIDDEN)))
    monkeypatch.setattr(admin_menu, "after_setup", after := AsyncMock())
    modal = ConnectModal(GERMAN, 10, menu=True)
    _submit_connect(modal, "yes")
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    _, colour = _notice(last_await(interaction.edit_original_response).kwargs["view"])
    assert colour == Colour.orange()
    after.assert_not_awaited()


#
#                                       DISCONNECT
#


@pytest.mark.parametrize("menu", [False, True])
async def test_a_disconnect_is_asked_about_first(runtime: Any, menu: bool) -> None:
    connect(runtime, 1, 10)
    if menu:
        interaction = await _press(await _overview(), _text("buttons.disconnect"))
        view = last_await(interaction.response.edit_message).kwargs["view"]
    else:
        interaction = admin_interaction()
        await run_admin(interaction, AdminAction.DISCONNECT)
        view = last_await(interaction.response.send_message).kwargs["view"]

    assert isinstance(view, DisconnectView)
    assert _text("disconnect.question") in _shown(view)
    second = translate(GERMAN, "global_chat.menu.back") if menu else _text("disconnect.cancel")
    assert [button.label for button in _buttons(view)] == [second, _text("disconnect.confirm")]  # the way out first


@pytest.mark.parametrize("menu", [False, True])
@pytest.mark.parametrize(("removed", "key"), [(True, "success"), (False, "not_connected")])
async def test_yes_disconnects_and_shows_the_result(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, removed: bool, key: str, menu: bool
) -> None:
    monkeypatch.setattr(setup_service, "remove", removal := AsyncMock(return_value=removed))

    pressed = await _press(DisconnectView(GERMAN, menu=menu), _text("disconnect.confirm"))

    removal.assert_awaited_once_with(runtime, 1)
    pressed.response.defer.assert_awaited_once_with()
    shown = last_await(pressed.edit_original_response).kwargs["view"]
    notice, colour = _notice(shown)
    assert notice == translate(GERMAN, f"global_chat.setup.remove.{key}")
    assert colour == (Colour.green() if removed else Colour.orange())
    assert isinstance(shown, AdminView) is menu  # asked by the command, there is no overview to show
    assert bool(_buttons(shown)) is menu


async def test_back_keeps_the_server_connected(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(runtime, 1, 10)
    monkeypatch.setattr(setup_service, "remove", removal := AsyncMock())

    pressed = await _press(DisconnectView(GERMAN, menu=True), translate(GERMAN, "global_chat.menu.back"))

    assert isinstance(last_await(pressed.response.edit_message).kwargs["view"], AdminView)
    removal.assert_not_awaited()


async def test_cancel_keeps_the_server_connected(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup_service, "remove", removal := AsyncMock())

    pressed = await _press(DisconnectView(GERMAN, menu=False), _text("disconnect.cancel"))

    shown = last_await(pressed.response.edit_message).kwargs["view"]
    assert _notice(shown) == (_text("disconnect.cancelled"), Colour.orange())
    assert not _buttons(shown)
    removal.assert_not_awaited()


#
#                                       CLOSE AND OPEN
#


@pytest.mark.parametrize(
    ("action", "status"), [(AdminAction.CLOSE, GuildStatus.ACTIVE), (AdminAction.OPEN, GuildStatus.CLOSED)]
)
async def test_the_reason_is_empty_and_has_a_placeholder(runtime: Any, action: AdminAction, status: GuildStatus) -> None:
    connect(runtime, 1, 10)
    runtime.registry.set_status(1, status, closed_reason="Spam")
    interaction = admin_interaction()

    await run_admin(interaction, action)

    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, ClosureModal)
    assert modal.reason_input.default is None
    assert modal.reason_input.placeholder == _text("close.reason.placeholder")  # the same for locking and opening


@pytest.mark.parametrize("menu", [False, True])
async def test_the_window_closes_the_chat_with_what_was_typed(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, menu: bool
) -> None:
    connect(runtime, 1, 10)

    async def closed(*_: Any, **__: Any) -> Any:
        return ToggleOutcome.CHANGED, runtime.registry.set_status(1, GuildStatus.CLOSED, closed_reason="Break")

    set_open = AsyncMock(side_effect=closed)
    monkeypatch.setattr(setup_service, "set_open", set_open)
    modal = ClosureModal(GERMAN, opened=False, menu=menu)
    modal.when_input._value = "  "
    modal.reason_input._value = " Break "
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    assert last_await(set_open).kwargs == {"opened": False, "until": None, "reason": "Break"}
    if menu:
        _, colour = _notice(last_await(interaction.response.edit_message).kwargs["view"])
        assert colour == Colour.green()
        interaction.response.send_message.assert_not_awaited()
    else:
        assert last_await(interaction.response.send_message).kwargs == {"ephemeral": True}


async def test_a_time_that_cannot_be_read_is_told_on_the_overview(runtime: Any) -> None:
    connect(runtime, 1, 10)
    modal = ClosureModal(GERMAN, opened=False, menu=True)
    modal.when_input._value = "soon"
    modal.reason_input._value = ""
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    notice, colour = _notice(last_await(interaction.response.edit_message).kwargs["view"])
    assert notice == translate(GERMAN, "global_chat.setup.closure.invalid_duration", limit=CLOSURE_MAX_DAYS)
    assert colour == Colour.orange()
