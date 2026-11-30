from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException
from discord.app_commands import CommandSyncFailure, TranslationError

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.admin import owner_commands
from features.admin.owner_commands import OwnerCommands, setup

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


class _SyncFailure(CommandSyncFailure):
    """A failed sync - without the commands discord.py wants to describe it."""

    def __init__(self) -> None:
        Exception.__init__(self, "sync failed")


def _http(status: int) -> HTTPException:
    return HTTPException(SimpleNamespace(status=status, reason="reason"), "failed")


def _forbidden() -> Forbidden:
    return Forbidden(SimpleNamespace(status=403, reason="reason"), "missing scope")


@pytest.fixture
def languages(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    guild, user = AsyncMock(return_value=GERMAN), AsyncMock(return_value=ENGLISH)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(owner_commands, "get_guild_language", guild)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(owner_commands, "get_user_language", user)
    return SimpleNamespace(guild=guild, user=user)


def _client(
    *, synced: list[object] | None = None, sync_error: Exception | None = None, fetched: list[object] | None = None
) -> MagicMock:
    client = MagicMock()
    client.tree.sync = AsyncMock(return_value=synced or [], side_effect=sync_error)
    client.tree.fetch_commands = AsyncMock(return_value=fetched or [])
    return client


def _context(client: MagicMock, *, guild_id: int | None = 5) -> MagicMock:
    context = MagicMock()
    context.guild = MagicMock(id=guild_id) if guild_id is not None else None
    context.author = MagicMock(id=77)
    context.reply = AsyncMock()
    context.bot = client
    return context


async def _sync(client: MagicMock, context: MagicMock, guilds: str | None = None) -> str:
    await OwnerCommands(client).sync.callback(OwnerCommands(client), context, guilds)  # type: ignore[call-arg, arg-type]
    return str(context.reply.await_args_list[-1].args[0])


async def test_without_an_argument_the_commands_are_synchronized_for_all_servers_and_counted(
    languages: SimpleNamespace,
) -> None:
    client = _client(synced=[1, 2, 3])

    reply = await _sync(client, _context(client))

    client.tree.sync.assert_awaited_once_with(guild=None)
    assert reply == translate(GERMAN, "admin.sync.success.single", count=3)  # in the language of the server


async def test_with_a_tilde_they_are_synchronized_for_this_server_only(languages: SimpleNamespace) -> None:
    client = _client(synced=[1])
    context = _context(client)

    reply = await _sync(client, context, "~")

    client.tree.sync.assert_awaited_once_with(guild=context.guild)
    assert reply == translate(GERMAN, "admin.sync.success.all", count=1)


async def test_outside_a_server_the_reply_is_in_the_language_of_the_user(languages: SimpleNamespace) -> None:
    client = _client(synced=[1, 2])

    reply = await _sync(client, _context(client, guild_id=None))

    assert reply == translate(ENGLISH, "admin.sync.success.single", count=2)
    languages.user.assert_awaited_once_with(77)


@pytest.mark.parametrize("error", [_SyncFailure(), TranslationError("bad name", context=MagicMock())])
async def test_a_command_with_invalid_data_is_reported(languages: SimpleNamespace, error: Exception) -> None:
    client = _client(sync_error=error)

    assert await _sync(client, _context(client)) == translate(GERMAN, "admin.sync.error.invalid_data")


async def test_a_bot_that_was_not_invited_with_the_command_scope_is_reported(languages: SimpleNamespace) -> None:
    client = _client(sync_error=_forbidden())

    assert await _sync(client, _context(client)) == translate(GERMAN, "admin.sync.error.forbidden")


@pytest.mark.parametrize(("guilds", "expect_guild"), [(None, False), ("~", True)])
async def test_a_sync_that_only_looked_failed_is_counted_from_what_discord_has(
    languages: SimpleNamespace, guilds: str | None, expect_guild: bool
) -> None:
    client = _client(sync_error=_http(500), fetched=[1, 2, 3, 4])
    context = _context(client)

    reply = await _sync(client, context, guilds)

    client.tree.fetch_commands.assert_awaited_once_with(guild=context.guild if expect_guild else None)
    assert "4" in reply


async def test_the_cog_is_registered_with_the_bot() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await setup(client)

    assert isinstance(client.add_cog.await_args_list[-1].args[0], OwnerCommands)
