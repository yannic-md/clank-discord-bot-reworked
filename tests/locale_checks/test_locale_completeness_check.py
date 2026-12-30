import json
import subprocess
from pathlib import Path

import pytest

from scripts.locales import check_locale_completeness

COMMANDS: dict[str, object] = {"templates": {"name": "templates", "description": "Templates"}}


@pytest.fixture
def locales(tmp_path, monkeypatch):
    """Write `locales/{de,en}/<file>.json` below a folder of its own, which the check reads."""
    monkeypatch.chdir(tmp_path)

    def write(en: object, de: object, *, name: str = "menu") -> None:
        for language, content in (("en", en), ("de", de)):
            folder: Path = tmp_path / "locales" / language
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "commands.json").write_text(json.dumps(COMMANDS), encoding="utf-8")
            text: str = content if isinstance(content, str) else json.dumps(content)
            (folder / f"{name}.json").write_text(text, encoding="utf-8")

    return write


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    """The exit code and output of the script."""
    code: int = check_locale_completeness.main(argv)
    return code, capsys.readouterr().out


def test_sound_files_pass(locales, capsys):
    texts = {"hello": "Hello {name} <:hi:1>\nUse `/templates action:new`", "items": {"one": "1", "other": "{count}"}}
    locales(texts, texts)

    assert run(capsys) == (0, "OK - 2 domain(s) fully translated for every supported language.\n")


@pytest.mark.parametrize(
    ("english", "german", "problem"),
    [
        ({"a": "x", "b": "y"}, {"a": "x"}, "missing key 'b'"),
        ({"a": "x"}, {"a": "x", "b": "y"}, "extra key 'b'"),
        ({"a": "{name}"}, {"a": "{nmae}"}, "'menu.a' has the placeholders ['nmae'], en has ['name']"),
        ({"a": "{name}"}, {"a": "Name"}, "'menu.a' has the placeholders [], en has ['name']"),
        ({"a": "ok"}, {"a": "a { b"}, "'menu.a' cannot be formatted"),
        ({"a": "ok"}, {"a": "a {} b"}, "'menu.a' has a placeholder without a name"),
        ({"a": "ok"}, {"a": "  "}, "'menu.a' is empty"),
        ({"a": "ok"}, {"a": 5}, "'menu.a' is no text: 5"),
        ({"a": "ok"}, {"a": ["x"]}, "'menu.a' is no text: [\"x\"]"),
        ({"a": {"one": "1", "other": "n"}}, {"a": {"one": "1"}}, "'menu.a' has plural forms, but not 'other'"),
        ({"a": {"one": "1", "other": "n"}}, {"a": {"one": "1", "other": 2}}, "'menu.a' has a plural form that is no text"),
        ({"a": "`/templates`"}, {"a": "`/vorlagen`"}, "'menu.a' mentions `/vorlagen`, but there is no command"),
        ({"a": "`/templates`"}, {"a": "`/templates neu`"}, "mentions `/templates neu`, but there is no command named 'neu'"),
        ({"a": "ok"}, '{"a": "ok", "a": "ok"}', "key 'a' appears 2 times"),
    ],
)
def test_a_broken_text_fails(locales, capsys, english, german, problem):
    locales(english, german)

    code, printed = run(capsys)

    assert code == 1
    assert problem in printed


def test_a_file_the_default_language_does_not_have_fails(locales, capsys, tmp_path):
    locales({"a": "x"}, {"a": "x"})
    (tmp_path / "locales" / "de" / "old.json").write_text('{"a": "x"}', encoding="utf-8")

    code, printed = run(capsys)

    assert code == 1
    assert "old.json: file does not exist for en" in printed


def test_a_language_folder_the_bot_does_not_know_fails(locales, capsys, tmp_path):
    locales({"a": "x"}, {"a": "x"})
    french: Path = tmp_path / "locales" / "fr"
    french.mkdir()
    (french / "menu.json").write_text('{"a": "x"}', encoding="utf-8")
    (tmp_path / "locales" / "drafts").mkdir()  # (a folder without texts is nobody's language)

    code, printed = run(capsys)

    assert code == 1
    assert "Found 1 translation problem(s)" in printed
    assert "fr: not in SupportedLanguage" in printed


@pytest.mark.parametrize("german", ["a\nb <:hi:1>", "a b <:hi:2>"])
def test_another_layout_is_a_warning_that_does_not_fail(locales, capsys, german):
    locales({"a": "a b <:hi:1>"}, {"a": german})

    code, printed = run(capsys)

    assert code == 0
    assert "'menu.a' has other line breaks or custom emojis in de than in en" in printed


def commit(folder: Path) -> None:
    """Commit everything below `folder` to a new repository."""
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "texts"]):
        identity: list[str] = ["-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *identity, *command], cwd=folder, check=True)


def test_since_lists_what_changed_in_one_language_only(locales, capsys, tmp_path):
    locales({"a": "one", "b": "two", "c": "three"}, {"a": "eins", "b": "zwei", "c": "drei"})
    commit(tmp_path)
    locales({"a": "one", "b": "2", "c": "three"}, {"a": "1", "b": "2", "c": "drei"})
    locales({"new": "x"}, {"new": "y"}, name="later")  # (a file that did not exist yet is no change of one side)

    code, printed = run(capsys, "--since", "HEAD")

    assert code == 0
    assert "1 warning(s)" in printed
    assert "'menu.a' changed since HEAD in de, not in en" in printed


def test_since_an_unknown_ref_fails(locales, capsys, tmp_path):
    locales({"a": "x"}, {"a": "x"})
    commit(tmp_path)

    code, printed = run(capsys, "--since", "nowhere")

    assert code == 1
    assert "git knows no commit 'nowhere'" in printed
