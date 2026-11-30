from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from discord import Interaction, Locale
from discord.app_commands import locale_str
from discord.ext.commands import Context

from core.discord_api import checks, perms
from core.discord_api.checks import is_owner
from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from core.i18n import discord_translator
from core.i18n.discord_translator import CatalogTranslator, cmd


def _context(author_id: int) -> MagicMock:
    context: Any = MagicMock(spec=Context)
    context.author = SimpleNamespace(id=author_id)
    return context


def _interaction(user_id: int) -> MagicMock:
    interaction: Any = MagicMock(spec=Interaction)
    interaction.user = SimpleNamespace(id=user_id)
    return interaction


# ------------------------------------------------------------------ the owner


@pytest.mark.parametrize("make", [_context, _interaction])
def test_the_owner_passes_and_everybody_else_does_not(make: object, monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(checks, "OWNER_ID", "42")

    assert is_owner(make(42)) is True  # type: ignore[operator]
    assert is_owner(make(43)) is False  # type: ignore[operator]


def test_nobody_is_the_owner_while_the_owner_is_the_default_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(checks, "OWNER_ID", "0")

    assert is_owner(_context(1)) is False


def test_an_owner_id_that_is_no_number_lets_everybody_through(monkeypatch: pytest.MonkeyPatch) -> None:
    # the check only compares when the configured owner is a number: with anything else it does not restrict
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(checks, "OWNER_ID", "not-a-number")

    assert is_owner(_context(1)) is True


# ------------------------------------------------------------------ the permission set


def test_the_permission_set_is_a_command_check() -> None:
    assert callable(perms.perms_send_message)  # the decorator the commands put on themselves


# ------------------------------------------------------------------ command names in the languages of Discord


def test_a_command_is_built_from_the_text_of_the_default_language_and_its_key() -> None:
    key = "builder.buttons.preview"

    text = cmd(key)

    assert isinstance(text, locale_str) and str(text) == "Preview" and text.extras["key"] == key
    assert DEFAULT_LANGUAGE is SupportedLanguage.ENGLISH


def test_a_command_without_a_text_in_the_default_language_cannot_be_built() -> None:
    with pytest.raises(KeyError, match="No 'en' command-metadata translation"):
        cmd("no.such.key")


@pytest.mark.parametrize(
    ("locale", "expected"),
    [(Locale.german, "Vorschau"), (Locale.american_english, "Preview"), (Locale.british_english, "Preview")],
)
async def test_a_command_text_is_translated_for_the_locales_the_bot_knows(locale: Locale, expected: str) -> None:
    string = locale_str("Preview", key="builder.buttons.preview")

    assert await CatalogTranslator().translate(string, locale, MagicMock()) == expected


async def test_a_locale_the_bot_does_not_know_gets_nothing_so_discord_keeps_the_default() -> None:
    string = locale_str("Preview", key="builder.buttons.preview")

    assert await CatalogTranslator().translate(string, Locale.japanese, MagicMock()) is None


async def test_a_text_without_a_key_or_with_a_key_the_catalog_lacks_gets_nothing() -> None:
    translator = CatalogTranslator()

    assert await translator.translate(locale_str("No key"), Locale.german, MagicMock()) is None
    assert await translator.translate(locale_str("x", key="no.such.key"), Locale.german, MagicMock()) is None
    assert discord_translator._DISCORD_LOCALE_TO_LANGUAGE[Locale.german] is SupportedLanguage.GERMAN
