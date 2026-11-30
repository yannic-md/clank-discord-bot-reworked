import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import Forbidden, HTTPException
from discord.app_commands import BotMissingPermissions, MissingPermissions
from discord.ext.commands import CommandError, CommandNotFound
from discord.ext.commands.errors import BotMissingPermissions as CommandBotMissingPermissions
from discord.ext.commands.errors import MissingPermissions as CommandMissingPermissions

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from core.setup import errors

# noinspection PyProtectedMember
from core.setup.errors import (
    _format_permissions,
    _notify_error_channel,
    _permission_error,
    _reply_to_interaction,
    _save_dump,
    _translate_permission,
    _unwrap,
    command_error_handler,
    error_handler,
)

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


def _response(status: int = 500) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _boom() -> RuntimeError:
    """An error that was raised somewhere, so that it has a traceback."""
    try:
        raise RuntimeError("boom")
    except RuntimeError as error:
        return error


# ------------------------------------------------------------------ helpers


def test_the_error_a_wrapper_was_raised_from_is_the_one_that_counts() -> None:
    inner = ValueError("inner")
    try:
        raise RuntimeError("wrapper") from inner
    except RuntimeError as wrapper:
        assert _unwrap(wrapper) is inner

    plain = KeyError("plain")
    assert _unwrap(plain) is plain


def test_a_permission_is_named_in_the_language_of_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _translate_permission(GERMAN, "manage_roles") != "Manage Roles"  # the catalog has a German name

    names = {GERMAN: None, ENGLISH: "Manage Roles"}
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(errors, "lookup", lambda lang, key: names[lang])
    assert _translate_permission(GERMAN, "manage_roles") == "Manage Roles"  # the default language steps in


def test_a_permission_that_is_in_no_catalog_is_named_after_its_flag() -> None:
    assert _translate_permission(GERMAN, "made_up_guild_flag") == "Made Up Server Flag"


def test_the_missing_permissions_are_listed_in_capitals() -> None:
    text = _format_permissions(ENGLISH, ["made_up_flag", "other_made_up_flag"])

    assert text == "MADE UP FLAG, OTHER MADE UP FLAG"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (BotMissingPermissions(["manage_roles"]), "errors.no_permission.bot"),
        (CommandBotMissingPermissions(["manage_roles"]), "errors.no_permission.bot"),
        (MissingPermissions(["manage_roles"]), "errors.no_permission.user"),
        (CommandMissingPermissions(["manage_roles"]), "errors.no_permission.user"),
    ],
)
def test_a_missing_permissions_error_says_who_lacks_what(error: Exception, key: str) -> None:
    assert _permission_error(error) == (key, ["manage_roles"])


def test_any_other_error_is_no_permission_error() -> None:
    assert _permission_error(RuntimeError("x")) is None


def test_a_traceback_that_is_too_long_for_a_message_is_saved_to_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(errors, "ERROR_DUMP_DIR", tmp_path / "dumps")

    path = _save_dump("a very long traceback")

    assert path.parent == tmp_path / "dumps" and path.read_text(encoding="utf-8") == "a very long traceback"
    assert _save_dump("another") != path  # every dump has a file of its own


# ------------------------------------------------------------------ replying


def _interaction(*, done: bool = False, command_name: str | None = "ping") -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.id = 99
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = done
    interaction.response.send_message = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    interaction.command = SimpleNamespace(qualified_name=command_name) if command_name else None
    interaction.client = MagicMock()
    return interaction


async def test_an_interaction_that_is_not_answered_yet_gets_the_message_as_its_answer() -> None:
    interaction = _interaction(done=False)

    await _reply_to_interaction(interaction, "oops")

    interaction.response.send_message.assert_awaited_once_with("oops", ephemeral=True)
    interaction.followup.send.assert_not_awaited()


async def test_an_interaction_that_was_answered_gets_the_message_as_a_follow_up() -> None:
    interaction = _interaction(done=True)

    await _reply_to_interaction(interaction, "oops")

    interaction.followup.send.assert_awaited_once_with("oops", ephemeral=True)
    interaction.response.send_message.assert_not_awaited()


async def test_a_reply_that_cannot_be_delivered_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    interaction = _interaction()
    interaction.response.send_message.side_effect = HTTPException(_response(), "expired")

    with caplog.at_level(logging.WARNING, logger="discord"):
        await _reply_to_interaction(interaction, "oops")

    assert "Could not deliver error reply for interaction 99" in caplog.text


# ------------------------------------------------------------------ the error-log channel


def _client(*, channel: object | None, guild: bool = True) -> MagicMock:
    client = MagicMock()
    home = MagicMock()
    home.get_channel_or_thread.return_value = channel
    client.get_guild.return_value = home if guild else None
    return client


def _channel() -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    return channel


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(errors, "HOME_GUILD_ID", "11")
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(errors, "ERROR_LOG_ID", "22")
    monkeypatch.setattr(errors, "ERROR_DUMP_DIR", tmp_path / "dumps")


async def test_nothing_is_forwarded_without_an_error_log_channel_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(channel=_channel())
    for home, log in (("0", "22"), ("11", "0")):
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(errors, "HOME_GUILD_ID", home)
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(errors, "ERROR_LOG_ID", log)

        await _notify_error_channel(client, "ping", _boom())

    client.get_guild.assert_not_called()


async def test_nothing_is_forwarded_when_the_server_or_the_channel_is_not_there(configured: None) -> None:
    channel = _channel()

    await _notify_error_channel(_client(channel=channel, guild=False), "ping", _boom())
    await _notify_error_channel(_client(channel=None), "ping", _boom())
    await _notify_error_channel(_client(channel=MagicMock(spec=discord.CategoryChannel)), "ping", _boom())

    channel.send.assert_not_awaited()


async def test_a_short_traceback_goes_to_the_channel_as_it_is(configured: None) -> None:
    channel = _channel()

    await _notify_error_channel(_client(channel=channel), "ping", _boom())

    content = channel.send.await_args_list[-1].kwargs["content"]
    assert content.startswith("```py\nCOMMAND ERROR (/ping):") and "RuntimeError: boom" in content


async def test_a_traceback_that_is_too_long_is_saved_and_only_its_place_is_told(configured: None, tmp_path: Path) -> None:
    channel = _channel()
    error = RuntimeError("x" * 3000)

    await _notify_error_channel(_client(channel=channel), "ping", error)

    content = channel.send.await_args_list[-1].kwargs["content"]
    assert "Too long, saved to " in content and "dumps" in content
    (dump,) = (tmp_path / "dumps").iterdir()
    assert "x" * 3000 in dump.read_text(encoding="utf-8")


async def test_a_channel_that_cannot_be_written_to_is_only_logged(
    configured: None, caplog: pytest.LogCaptureFixture
) -> None:
    channel = _channel()
    channel.send.side_effect = HTTPException(_response(), "no")

    with caplog.at_level(logging.WARNING, logger="discord"):
        await _notify_error_channel(_client(channel=channel), "ping", _boom())

    assert "Could not forward error notification to the error-log channel for command 'ping'" in caplog.text


# ------------------------------------------------------------------ the handlers


@pytest.fixture
def language(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(return_value=ENGLISH)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(errors, "get_language", mock)
    return mock


@pytest.fixture
def forwarded(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(errors, "_notify_error_channel", mock)
    return mock


async def test_an_error_that_was_handled_already_is_not_handled_again(language: AsyncMock, forwarded: AsyncMock) -> None:
    error = RuntimeError("x")
    setattr(error, errors._HANDLED_ATTR, True)
    interaction = _interaction()

    await error_handler(interaction, error)  # type: ignore[arg-type]

    interaction.response.send_message.assert_not_awaited()
    forwarded.assert_not_awaited()


async def test_a_bot_without_the_right_to_do_something_says_so(language: AsyncMock, forwarded: AsyncMock) -> None:
    interaction = _interaction()
    try:
        raise RuntimeError("wrapper") from Forbidden(_response(403), "Missing Permissions")
    except RuntimeError as wrapper:
        await error_handler(interaction, wrapper)  # type: ignore[arg-type]

    sent = interaction.response.send_message.await_args_list[-1].args[0]
    assert sent == translate(ENGLISH, "errors.no_permission.fallback")
    forwarded.assert_not_awaited()


async def test_a_missing_permission_is_named_in_the_reply(language: AsyncMock, forwarded: AsyncMock) -> None:
    interaction = _interaction()

    await error_handler(interaction, MissingPermissions(["made_up_flag"]))

    sent = interaction.response.send_message.await_args_list[-1].args[0]
    assert "MADE UP FLAG" in sent
    forwarded.assert_not_awaited()


async def test_an_unexpected_error_is_logged_answered_and_forwarded(
    language: AsyncMock, forwarded: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    interaction = _interaction(command_name="settings language")
    error = _boom()

    with caplog.at_level(logging.ERROR, logger="discord"):
        await error_handler(interaction, error)  # type: ignore[arg-type]

    assert "Unhandled error in app command 'settings language'" in caplog.text
    assert interaction.response.send_message.await_args_list[-1].args[0] == translate(ENGLISH, "errors.unexpected")
    forwarded.assert_awaited_once_with(interaction.client, "settings language", error)


async def test_an_error_outside_a_command_is_named_as_such(language: AsyncMock, forwarded: AsyncMock) -> None:
    interaction = _interaction(command_name=None)

    await error_handler(interaction, _boom())  # type: ignore[arg-type]

    assert forwarded.await_args_list[-1].args[1] == "<unknown command>"


async def test_the_errors_of_prefix_commands_are_ignored() -> None:
    handler: Any = command_error_handler
    assert await handler(MagicMock(), CommandNotFound("nope")) is None
    assert await handler(MagicMock(), CommandError("other")) is None
