import re
from collections.abc import Iterator
from typing import Any

import pytest

from core.enums.language import SupportedLanguage
from core.i18n.catalog import CATALOG
from core.i18n.translator import lookup, translate

HEAD = "builder.library"
OLD_COMMAND = re.compile(r"/template\b(?!s)")
"""What the texts used to send people to, from the time the library had several commands: `/template import`."""


def _strings(node: object) -> Iterator[tuple[str, str]]:
    """Every text below `node`, with the path it has."""
    if isinstance(node, str):
        yield "", node
    elif isinstance(node, dict):
        for key, value in node.items():
            for path, text in _strings(value):
                yield f"{key}.{path}".rstrip("."), text


def _library(language: SupportedLanguage) -> object:
    builder = CATALOG[language]["builder"]
    assert isinstance(builder, dict)
    return builder["library"]


def _text(language: SupportedLanguage, key: str, **variables: Any) -> str:
    return translate(language, f"{HEAD}.{key}", **variables)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_no_text_sends_people_to_a_command_the_library_no_longer_has(language: SupportedLanguage) -> None:
    stale = [path for path, text in _strings(_library(language)) if OLD_COMMAND.search(text)]

    assert stale == []


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_what_is_told_after_an_export_names_the_command_and_the_button_that_import_it_again(
    language: SupportedLanguage,
) -> None:
    command = lookup(language, "commands.templates.name")
    assert command is not None

    text = _text(language, "export.done", name="Welcome")

    assert f"`/{command}`" in text  # `/vorlagen` or `/templates` - the one the bot has in this language
    assert _text(language, "buttons.import") in text and "Welcome" in text


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_texts_about_files_and_actions_name_the_buttons_that_are_meant(language: SupportedLanguage) -> None:
    assert _text(language, "buttons.export") in _text(language, "errors.import_invalid")  # the file is made with it
    assert _text(language, "buttons.content") in _text(language, "send.interactive")  # it opens the template in the builder


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_what_is_told_after_sending_links_to_the_message(language: SupportedLanguage) -> None:
    url = "https://discord.com/channels/1/7/42"

    text = _text(language, "send.done", name="Welcome", channel="<#7>", jump_url=url)

    assert f"]({url})" in text and "<#7>" in text  # a link - and the channel as a mention beside it, not inside it


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_what_is_told_about_a_template_of_the_other_kind_names_the_command_that_lists_everything(
    language: SupportedLanguage,
) -> None:
    command = lookup(language, "commands.templates.name")
    assert command is not None

    text = _text(language, "import.other_kind", kind=_text(language, "kind.container"))

    assert f"`/{command}`" in text and _text(language, "kind.container") in text
