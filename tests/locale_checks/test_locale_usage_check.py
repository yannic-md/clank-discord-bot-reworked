import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from core.i18n.catalog import CATALOG
from scripts.locales import check_locale_usage
from scripts.locales.check_locale_usage import Report, check

# noinspection PyProtectedMember
from scripts.locales.utils._texts import flatten, load_texts

HEADER = """
from enum import StrEnum

from discord import SelectOption, TextStyle
from discord.ui import Button, Label, Modal, TextDisplay, TextInput, View, button

from core.i18n.translator import translate


def _text(language, key, /, **variables):
    return translate(language, f"menu.{key}", **variables)

"""


def project(root: Path, source: str, texts: Mapping[str, object], german: Mapping[str, object] | None = None) -> Report:
    """Check a project of one source file and one locale domain, `menu`."""
    (root / "features").mkdir(exist_ok=True)
    (root / "features" / "screen.py").write_text(HEADER + source, encoding="utf-8")
    for language, content in (("en", texts), ("de", texts if german is None else german)):
        folder: Path = root / "locales" / language
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "menu.json").write_text(json.dumps(content), encoding="utf-8")
    return check(root)


def test_a_sound_project_has_nothing_to_report(tmp_path):
    report = project(
        tmp_path,
        """
def show(language, name):
    return TextDisplay(_text(language, "hello", name=name)), Button(label=_text(language, "open"))
""",
        {"hello": "Hello {name}", "open": "Open"},
    )

    assert report.errors == []
    assert report.warnings == []
    assert report.requests == 2


@pytest.mark.parametrize("call", ['translate(language, "menu.opne")', '_text(language, "opne")'])
def test_a_key_without_a_text_is_reported_where_it_is_written(tmp_path, call):
    report = project(tmp_path, f"def show(language):\n    return {call}\n", {"open": "Open"})

    line: int = len(HEADER.splitlines()) + 2
    assert report.errors == [f"features/screen.py:{line}: no text for key 'menu.opne' in de, en"]


def test_a_key_that_only_one_language_has_is_reported(tmp_path):
    report = project(tmp_path, 'def show(language):\n    return _text(language, "open")\n', {"open": "Open"}, german={})

    assert any("no text for key 'menu.open' in de" in error for error in report.errors)


@pytest.mark.parametrize(
    "call",
    [
        '_text(language, "hello", nmae=name)',
        '_text(language, "hello")',
        'translate(language, "menu.hello", user=name)',
    ],
)
def test_a_placeholder_the_code_does_not_fill_is_reported(tmp_path, call):
    report = project(tmp_path, f"def show(language, name):\n    return {call}\n", {"hello": "Hello {name}"})

    assert len(report.errors) == 2  # (once per language)
    assert "asks for {name}, which the code does not pass" in report.errors[0]


def test_language_and_key_are_variables_when_given_as_keywords(tmp_path):
    report = project(
        tmp_path,
        'def show(language):\n    return translate(language, "menu.now", language="DE", key="x")\n',
        {"now": "Now {language} {key}"},
    )

    assert report.errors == []


def test_variables_that_cannot_be_read_are_not_guessed(tmp_path):
    report = project(
        tmp_path, 'def show(language, values):\n    return _text(language, "hello", **values)\n', {"hello": "Hi {name}"}
    )

    assert report.errors == []


def test_a_family_of_keys_only_needs_each_placeholder_from_one_request(tmp_path):
    report = project(
        tmp_path,
        """
def show(language, kind, name):
    if kind == "role":
        return _text(language, "line.role", role=name)
    return _text(language, f"line.{kind}", channel=name)
""",
        {"line": {"role": "Role {role}", "send": "Send to {channel}", "open": "Open {form}"}},
    )

    assert [error.split(": ", 1)[1] for error in report.errors] == [
        f"'menu.line.open' ({language}) asks for {{form}}, which the code does not pass" for language in ("de", "en")
    ]


def test_a_pluralized_text_needs_a_count(tmp_path):
    report = project(
        tmp_path,
        'def show(language):\n    return _text(language, "items")\n',
        {"items": {"one": "1 item", "other": "{count} items"}},
    )

    assert any("'menu.items' (en) has plural forms, but no count is passed" in error for error in report.errors)


def test_a_count_reaches_translate_through_the_helpers_variables(tmp_path):
    report = project(
        tmp_path,
        'def show(language, amount):\n    return _text(language, "items", count=amount)\n',
        {"items": {"one": "1 item", "other": "{count} items"}},
    )

    assert report.errors == []


@pytest.mark.parametrize(
    ("source", "component", "limit"),
    [
        ('Button(label=_text(language, "word"))', "Button.label", 80),
        ('Label(text=_text(language, "word"), component=TextInput())', "Label.text", 45),
        ('TextInput(placeholder=_text(language, "word"))', "TextInput.placeholder", 100),
        ('SelectOption(label="x", description=_text(language, "word"))', "SelectOption.description", 100),
        ('Modal(title=_text(language, "word")[:45])', "Modal.title", 45),
    ],
)
def test_a_text_too_long_for_its_component_is_reported(tmp_path, source, component, limit):
    report = project(
        tmp_path,
        f"def show(language):\n    return {source}\n",
        {"word": "ok"},
        german={"word": "x" * (limit + 1)},
    )

    assert len(report.errors) == 1
    assert f"'menu.word' (de) is at least {limit + 1} characters long, {component} takes {limit}" in report.errors[0]


def test_the_limit_follows_a_text_through_helpers_classes_and_literal_parts(tmp_path):
    report = project(
        tmp_path,
        """
def add_button(label):
    return Button(label=label)


def heading(language):
    return f"Nr. {_text(language, 'word')}"


class _Base(Modal):
    def __init__(self, language, title_key):
        super().__init__(title=_text(language, title_key))


class Edit(_Base):
    def __init__(self, language):
        super().__init__(language, title_key="title")


class Menu(View):
    def fill(self, language):
        self.go.label = _text(language, "go")

    @button(label="replaced")
    async def go(self, interaction, pressed):
        pass


def show(language):
    return add_button(heading(language))
""",
        {"word": "x" * 77, "title": "t" * 46, "go": "g" * 81},
    )

    found: str = "\n".join(report.errors)
    assert "'menu.word' (en) is at least 81 characters long, Button.label takes 80" in found
    assert "'menu.title' (en) is at least 46 characters long, Modal.title takes 45" in found
    assert "'menu.go' (en) is at least 81 characters long, Button.label takes 80" in found


def test_placeholders_do_not_count_towards_a_limit(tmp_path):
    report = project(
        tmp_path,
        'def show(language, name):\n    return Button(label=_text(language, "word", name=name))\n',
        {"word": "x" * 80 + "{name}"},
    )

    assert report.errors == []


def test_a_text_written_into_a_component_is_reported(tmp_path):
    report = project(
        tmp_path,
        """
def add_button(label):
    return Button(label=label)


class Menu(View):
    @button(label="Zurück")
    async def back(self, interaction, pressed):
        pass


def show(language):
    return add_button("Speichern"), _text(language, "ok")
""",
        {"ok": "OK"},
    )

    assert sorted(error.split(": ", 1)[1] for error in report.errors) == [
        "Button.label shows 'Speichern', which is not in the locale files",
        "button.label shows 'Zurück', which is not in the locale files",
    ]


def test_names_from_constants_emojis_and_replaced_labels_are_no_written_texts(tmp_path):
    report = project(
        tmp_path,
        """
BRAND = "Clank's Chat"


class Menu(View):
    def fill(self, language, name):
        self.back.label = _text(language, "back")
        Button(label=BRAND)
        Button(label=f"#{name} 🔒")
        TextInput(default="Vorgabe")

    @button(label="Back")
    async def back(self, interaction, pressed):
        pass
""",
        {"back": "Back"},
    )

    assert report.errors == []


def test_a_text_nothing_asks_for_is_a_warning(tmp_path):
    report = project(
        tmp_path,
        """
def show(language):
    return _text(language, "open")


def later():
    return "menu.returned", "deep.tail"
""",
        {"open": "Open", "dead": "Dead", "returned": "x", "deep": {"tail": "y"}},
    )

    assert report.errors == []
    assert report.warnings == ["'menu.dead' is not asked for anywhere"]


ENUM = """
class Kind(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"


def label(language, kind: Kind):
    return _text(language, f"kind.{kind.value}.label")


def empty(language, kind: Kind):
    if kind is Kind.IMAGE:
        return _text(language, f"kind.{kind.value}.empty")
"""


def test_an_enum_member_without_any_text_is_reported(tmp_path):
    report = project(tmp_path, ENUM, {"kind": {"text": {"label": "Text"}, "image": {"label": "Image", "empty": "No image"}}})

    assert [error.split(": ", 1)[1].split(" (")[0] for error in report.errors] == [
        "Kind 'video' has no text in de",
        "Kind 'video' has no text in en",
    ]


def test_an_enum_member_is_not_missed_in_a_family_it_never_reaches(tmp_path):
    texts = {"text": {"label": "Text"}, "image": {"label": "Image", "empty": "No image"}, "video": {"label": "Video"}}

    assert project(tmp_path, ENUM, {"kind": texts}).errors == []


def test_a_value_an_if_rules_out_is_no_missing_key(tmp_path):
    report = project(
        tmp_path,
        """
OVERVIEW = "overview"


def about(language, category):
    return _text(language, f"about.{category}.info")


def show(language, category):
    if category == OVERVIEW:
        return _text(language, "about.overview.title")
    return about(language, category)


def start(language):
    return show(language, OVERVIEW)
""",
        {"about": {"overview": {"title": "All"}, "user": {"info": "User"}}},
    )

    assert report.errors == []


def test_an_if_on_another_name_does_not_hide_a_missing_key(tmp_path):
    report = project(
        tmp_path,
        """
def show(language, kind):
    if kind == "menu.gone":
        return None
    return translate(language, "menu.gone")
""",
        {},
    )

    assert any("no text for key 'menu.gone'" in error for error in report.errors)


def test_keys_built_from_what_is_only_known_at_runtime_are_not_guessed(tmp_path):
    report = project(
        tmp_path,
        """
def show(language, key, names):
    for name in names:
        _text(language, f"item.{name}")
    return translate(language, key)
""",
        {"item": {"a": "A"}},
    )

    assert report.errors == []


def test_the_script_prints_its_report_and_fails_on_errors(tmp_path, monkeypatch, capsys):
    project(tmp_path, 'def show(language):\n    return _text(language, "gone")\n', {"dead": "Dead"})
    monkeypatch.setattr(check_locale_usage, "ROOT", tmp_path)

    assert check_locale_usage.main() == 1
    printed: str = capsys.readouterr().out
    assert "'menu.dead' is not asked for anywhere" in printed
    assert "no text for key 'menu.gone'" in printed


def test_the_script_succeeds_on_a_sound_project(tmp_path, monkeypatch, capsys):
    project(tmp_path, 'def show(language):\n    return _text(language, "open")\n', {"open": "Open"})
    monkeypatch.setattr(check_locale_usage, "ROOT", tmp_path)

    assert check_locale_usage.main() == 0
    assert capsys.readouterr().out.startswith("OK - checked 1 key request(s)")


def test_the_checks_read_the_same_keys_as_the_bot():
    locales: Path = Path(__file__).parents[2] / "locales"

    for language, domains in CATALOG.items():
        assert load_texts(locales / language.value) == flatten(domains, "")
