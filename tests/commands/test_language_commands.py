from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.app_commands import Command

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.settings import language_commands
from features.settings.language_commands import LanguageSettings, setup

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The stored languages: the server speaks German, the user English."""
    names = ("get_guild_language", "set_guild_language", "get_user_language", "set_user_language")
    mocks = {name: AsyncMock() for name in names}
    mocks["get_guild_language"].return_value = GERMAN
    mocks["get_user_language"].return_value = ENGLISH
    for name, mock in mocks.items():
        monkeypatch.setattr(language_commands, name, mock)
    return SimpleNamespace(**mocks)


def _interaction(*, guild_id: int | None = 5) -> MagicMock:
    interaction = MagicMock()
    interaction.guild_id = guild_id
    interaction.user = MagicMock(id=77)
    interaction.response.send_message = AsyncMock()
    return interaction


def _cog() -> LanguageSettings:
    return LanguageSettings(MagicMock())


def _said(interaction: MagicMock) -> tuple[str, bool]:
    call = interaction.response.send_message.await_args
    return str(call.args[0]), call.kwargs["ephemeral"]


def _name(language: SupportedLanguage) -> str:
    return translate(language, f"common.language.{language.value}").upper()


async def test_the_language_of_the_server_is_shown_in_its_own_language(stored: SimpleNamespace) -> None:
    interaction = _interaction()

    await LanguageSettings.show.callback(_cog(), interaction)  # type: ignore[call-arg, arg-type]

    text, ephemeral = _said(interaction)
    assert ephemeral is True
    assert text == translate(GERMAN, "settings.guild_language.show.current", language=_name(GERMAN))
    stored.get_guild_language.assert_awaited_once_with(5)


async def test_a_new_language_of_the_server_is_stored_and_confirmed_in_it(stored: SimpleNamespace) -> None:
    interaction = _interaction()

    await LanguageSettings.set.callback(_cog(), interaction, ENGLISH)  # type: ignore[call-arg, arg-type]

    stored.set_guild_language.assert_awaited_once_with(5, ENGLISH)
    interaction.client.dispatch.assert_called_once_with("guild_language_changed", 5, ENGLISH)  # other modules keep caches
    text, ephemeral = _said(interaction)
    assert ephemeral is True
    assert text == translate(ENGLISH, "settings.guild_language.set.success", language=_name(ENGLISH))


async def test_the_language_of_the_user_is_shown_in_their_own_language(stored: SimpleNamespace) -> None:
    interaction = _interaction()

    await LanguageSettings.user_show.callback(_cog(), interaction)  # type: ignore[call-arg, arg-type]

    text, _ = _said(interaction)
    assert text == translate(ENGLISH, "settings.user_language.show.current", language=_name(ENGLISH))
    stored.get_user_language.assert_awaited_once_with(77)


async def test_a_new_language_of_the_user_is_stored_and_confirmed_in_it(stored: SimpleNamespace) -> None:
    interaction = _interaction()

    await LanguageSettings.user_set.callback(_cog(), interaction, GERMAN)  # type: ignore[call-arg, arg-type]

    stored.set_user_language.assert_awaited_once_with(77, GERMAN)
    text, _ = _said(interaction)
    assert text == translate(GERMAN, "settings.user_language.set.success", language=_name(GERMAN))


def test_only_who_manages_the_server_may_see_and_change_its_language() -> None:
    permissions = LanguageSettings.guild_lang.default_permissions  # (Discord ignores it on a single command of a group)

    assert permissions is not None and permissions.manage_guild
    for command in LanguageSettings.guild_lang.commands:  # every one of them, also one that is added later
        assert cast("Command[Any, ..., Any]", command).checks, command.name


def test_each_group_of_the_cog_has_a_command_to_show_and_one_to_set() -> None:
    assert LanguageSettings.guild_lang.guild_only is True
    assert len(LanguageSettings.guild_lang.commands) == 2
    assert len(LanguageSettings.user_lang.commands) == 2


async def test_the_cog_is_registered_with_the_bot() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await setup(client)

    assert isinstance(client.add_cog.await_args_list[-1].args[0], LanguageSettings)
