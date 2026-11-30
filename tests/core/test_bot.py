from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Intents
from discord.ext.commands import CommandError, NoEntryPointError

from core import bot as bot_module
from core.bot import ClankReworked
from core.i18n.discord_translator import CatalogTranslator
from core.setup.dead_interactions import handle_dead_interaction
from core.setup.errors import error_handler


@pytest.fixture
def bot() -> ClankReworked:
    return ClankReworked("!", web_client=MagicMock(), intents=Intents.none())


async def test_a_new_bot_keeps_its_web_client_and_starts_with_nothing_loaded(bot: ClankReworked) -> None:
    assert bot.loaded_cogs_count == 0 and bot.synced_commands == [] and bot.sync_success is True
    assert bot.get_command("help") is None  # the default help command is taken out


async def test_starting_up_sets_the_translator_the_error_handler_and_the_listener_for_old_interactions(
    bot: ClankReworked, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_translator = AsyncMock()
    monkeypatch.setattr(bot.tree, "set_translator", set_translator)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(bot_module, "discover_extensions", lambda: [])

    await bot.setup_hook()

    assert isinstance(set_translator.await_args_list[-1].args[0], CatalogTranslator)
    assert bot.tree.on_error is error_handler
    assert handle_dead_interaction in bot.extra_events["on_interaction"]


async def test_every_extension_that_is_found_is_loaded_and_counted(
    bot: ClankReworked, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot.tree, "set_translator", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(bot_module, "discover_extensions", lambda: ["features.a", "features.b", "features.c"])
    load = AsyncMock(side_effect=[None, NoEntryPointError("features.b"), None])
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(bot, "load_extension", load)

    await bot.setup_hook()

    assert [call.args[0] for call in load.await_args_list] == ["features.a", "features.b", "features.c"]
    assert bot.loaded_cogs_count == 2  # the one without an entry point is skipped, not counted


async def test_the_bot_greets_the_console_with_its_name_and_numbers(
    bot: ClankReworked, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bot._connection.user = SimpleNamespace(name="Clank")  # type: ignore[assignment]
    bot.loaded_cogs_count = 7

    await bot.on_ready()

    out: str = capsys.readouterr().out
    assert "Developed by Yannic | Clank" in out and "Loaded Cogs: 7" in out and "Shard-Count: " in out
    assert "────────────" in out


async def test_a_bot_that_is_ready_has_a_user(bot: ClankReworked) -> None:
    bot._connection.user = None

    with pytest.raises(AssertionError):
        await bot.on_ready()


async def test_the_errors_of_prefix_commands_go_to_the_central_handler(
    bot: ClankReworked, monkeypatch: pytest.MonkeyPatch
) -> None:
    handler = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(bot_module, "command_error_handler", handler)
    context, error = MagicMock(), CommandError("x")

    await bot.on_command_error(context, error)

    handler.assert_awaited_once_with(context, error)
