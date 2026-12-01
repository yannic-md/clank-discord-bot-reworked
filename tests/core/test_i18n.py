import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Interaction
from discord.ext.commands import Context

from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from core.i18n import catalog, resolve, translator

# noinspection PyProtectedMember
from core.i18n.catalog import _load_catalog
from core.i18n.translator import lookup, translate

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


@pytest.fixture
def texts(monkeypatch: pytest.MonkeyPatch) -> dict[SupportedLanguage, Any]:
    """A small catalog to translate from; the German one lacks some of what the English one has."""
    catalog_: dict[SupportedLanguage, Any] = {
        ENGLISH: {
            "shop": {
                "greeting": "Hello {name}!",
                "only_english": "Only in English",
                "items": {"one": "{count} item", "other": "{count} items"},
                "plain_plural": {"one": "one thing", "other": "some things"},
                "broken": {"nested": {"deeper": "x"}},
            }
        },
        GERMAN: {"shop": {"greeting": "Hallo {name}!", "items": {"one": "{count} Ding", "other": "{count} Dinge"}}},
    }
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(translator, "CATALOG", catalog_)
    return catalog_


# ------------------------------------------------------------------ translating


def test_a_key_is_translated_into_the_language_with_its_variables(texts: object) -> None:
    assert translate(GERMAN, "shop.greeting", name="Yannic") == "Hallo Yannic!"
    assert translate(ENGLISH, "shop.greeting", name="Yannic") == "Hello Yannic!"


def test_a_pluralized_entry_takes_the_form_for_the_count_and_knows_the_count(texts: object) -> None:
    assert translate(ENGLISH, "shop.items", count=1) == "1 item"
    assert translate(ENGLISH, "shop.items", count=5) == "5 items"
    assert translate(GERMAN, "shop.items", count=0) == "0 Dinge"


def test_a_missing_translation_falls_back_to_the_default_language_and_says_so(
    texts: object, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="discord"):
        text = translate(GERMAN, "shop.only_english")

    assert text == "Only in English"
    assert "Missing translation 'shop.only_english' for language" in caplog.text


def test_a_key_that_exists_nowhere_is_returned_as_it_is_and_logged(texts: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="discord"):
        assert translate(ENGLISH, "shop.nothing") == "shop.nothing"
        assert translate(GERMAN, "nothing.at.all") == "nothing.at.all"

    assert "Missing translation 'shop.nothing' for default language" in caplog.text


def test_a_pluralized_entry_without_a_count_uses_its_first_form_and_logs(
    texts: object, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="discord"):
        text = translate(ENGLISH, "shop.plain_plural")

    assert text == "one thing"
    assert "Translation 'shop.plain_plural' is pluralized but no `count` was given" in caplog.text


def test_an_entry_that_is_no_text_is_returned_as_its_key_and_logged(texts: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="discord"):
        text = translate(ENGLISH, "shop.broken", count=1)  # a branch of the catalog with another branch in it

    assert text == "shop.broken"
    assert "Translation 'shop.broken' does not resolve to a string" in caplog.text


def test_a_plural_with_no_form_for_the_count_falls_back_to_other(texts: dict[SupportedLanguage, Any]) -> None:
    texts[ENGLISH]["shop"]["only_other"] = {"other": "{count} things"}

    assert translate(ENGLISH, "shop.only_other", count=1) == "1 things"


def test_a_language_with_its_own_plural_rule_uses_it(monkeypatch: pytest.MonkeyPatch, texts: object) -> None:
    monkeypatch.setitem(translator._PLURAL_RULES, GERMAN, lambda count: "other")

    assert translate(GERMAN, "shop.items", count=1) == "1 Dinge"


# ------------------------------------------------------------------ looking up without a fallback


def test_a_lookup_returns_the_text_of_one_language_only(texts: object) -> None:
    assert lookup(GERMAN, "shop.greeting") == "Hallo {name}!"
    assert lookup(GERMAN, "shop.only_english") is None  # no fallback to the default language
    assert lookup(GERMAN, "shop.items") is None  # a pluralized entry is no plain string
    assert lookup(GERMAN, "shop.greeting.deeper") is None


# ------------------------------------------------------------------ the locale files


def _write(path: Path, content: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")


def test_every_file_is_a_domain_and_folders_nest_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path / "de" / "common.json", {"yes": "Ja"})
    _write(tmp_path / "de" / "builder" / "embed.json", {"title": "Titel"})
    _write(tmp_path / "de" / "builder" / "builder.json", {"shared": "Geteilt"})  # the folder's own part
    monkeypatch.setattr(catalog, "LOCALES_DIR", tmp_path)

    loaded = _load_catalog()

    assert loaded[GERMAN] == {"common": {"yes": "Ja"}, "builder": {"embed": {"title": "Titel"}, "shared": "Geteilt"}}
    assert loaded[ENGLISH] == {}  # a language without a directory has no domains


def test_a_text_in_the_shared_part_of_a_folder_cannot_also_be_a_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "de" / "builder" / "builder.json", {"x": "a text"})
    _write(tmp_path / "de" / "builder" / "x" / "y.json", {"k": "v"})  # `builder.x` would be a folder as well
    monkeypatch.setattr(catalog, "LOCALES_DIR", tmp_path)

    with pytest.raises(ValueError, match="both a file and a directory"):
        _load_catalog()


def test_the_shared_part_of_a_folder_must_not_reuse_the_name_of_a_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "de" / "builder" / "a.json", {"title": "Titel"})
    _write(tmp_path / "de" / "builder" / "builder.json", {"a": "collides with the sibling domain"})
    monkeypatch.setattr(catalog, "LOCALES_DIR", tmp_path)

    with pytest.raises(ValueError, match=r"Locale key\(s\) \['a'\] collide with sibling domains"):
        _load_catalog()


def test_a_domain_cannot_be_both_a_file_and_a_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path / "de" / "a" / "x.json", {"k": "v"})
    _write(tmp_path / "de" / "a.json", {"k": "v"})
    monkeypatch.setattr(catalog, "LOCALES_DIR", tmp_path)

    with pytest.raises(ValueError, match="'a' is defined twice"):
        _load_catalog()


def test_the_real_catalog_has_both_languages() -> None:
    assert set(catalog.CATALOG) == set(SupportedLanguage)
    assert translate(ENGLISH, "builder.buttons.preview") == "Preview"


# ------------------------------------------------------------------ the language of a reply


def _context(*, guild_id: int | None) -> MagicMock:
    context = MagicMock(spec=Context)
    context.guild = MagicMock(id=guild_id) if guild_id is not None else None
    context.author = MagicMock(id=77)
    return context


def _interaction(*, guild_id: int | None) -> MagicMock:
    interaction = MagicMock(spec=Interaction)
    interaction.guild_id = guild_id
    interaction.user = MagicMock(id=77)
    return interaction


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncMock, AsyncMock]:
    guild, user = AsyncMock(return_value=GERMAN), AsyncMock(return_value=ENGLISH)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(resolve, "get_guild_language", guild)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(resolve, "get_user_language", user)
    return guild, user


async def test_a_command_in_a_server_replies_in_the_language_of_the_server(stored: tuple[AsyncMock, AsyncMock]) -> None:
    guild, user = stored

    assert await resolve.get_language(_context(guild_id=5)) is GERMAN
    assert await resolve.get_language(_interaction(guild_id=5)) is GERMAN

    assert guild.await_args_list[0].args == (5,) and user.await_count == 0


async def test_a_command_outside_a_server_replies_in_the_language_of_the_user(stored: tuple[AsyncMock, AsyncMock]) -> None:
    guild, user = stored

    assert await resolve.get_language(_context(guild_id=None)) is ENGLISH
    assert await resolve.get_language(_interaction(guild_id=None)) is ENGLISH

    assert user.await_args_list[0].args == (77,) and guild.await_count == 0


def test_the_default_language_is_english() -> None:
    assert DEFAULT_LANGUAGE is ENGLISH
