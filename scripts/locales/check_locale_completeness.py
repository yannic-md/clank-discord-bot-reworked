"""Check that all languages have the same texts and that no text is broken.

For example: a missing key, a `{placeholder}` that only one language has, a single `{`, an empty text, a slash command
that does not exist or a new language folder the bot does not know yet. Different line breaks or emojis are only a warning.

Run: python -m scripts.locales.check_locale_completeness
Add `--since HEAD` to also list the texts changed in one language only.
"""

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from scripts.locales.utils._locale_json import load_locale_json
from scripts.locales.utils._texts import (
    domain_of,
    flatten,
    forms,
    is_plural,
    load_texts,
    placeholders,
    tolerate_unprintable,
)

LOCALES_DIR = Path("locales")
# Discord gets these as they are: they are never formatted, so braces and placeholders mean nothing in them.
UNFORMATTED_DOMAINS: tuple[str, ...] = ("commands",)

_CUSTOM_EMOJI = re.compile(r"<a?:\w+:\d+>")
_COMMAND_REFERENCE = re.compile(r"`/([^`]+)`")
_COMMAND_WORD = re.compile(r"[-\w]+")


def _collect_paths(node: object, prefix: str = "") -> set[str]:
    """Collect every dotted leaf-path in a JSON tree.

    Args:
        node (object): The (sub-)tree to walk; a plain JSON value once recursion bottoms out.
        prefix (str): The dotted path accumulated so far.

    Returns:
        set[str]: Every leaf path, e.g. {"show.name", "set.parameter.description"}.
    """
    if not isinstance(node, dict):
        return {prefix} if prefix else set()

    paths: set[str] = set()
    for key, value in node.items():
        paths |= _collect_paths(value, f"{prefix}.{key}" if prefix else key)
    return paths


def check_domain(domain_file_name: str) -> list[str]:
    """Compare one domain file's key set for every non-default language against the default language.

    Args:
        domain_file_name (str): The JSON file to compare, relative to a language folder, e.g. "commands.json"
            or "global_chat/setup.json".

    Returns:
        list[str]: Human-readable descriptions of missing/extra keys, missing files, or
            duplicate JSON keys, empty if every language matches the default exactly.
    """
    default_file: Path = LOCALES_DIR / DEFAULT_LANGUAGE.value / domain_file_name
    default_data, default_duplicates = load_locale_json(default_file)
    default_paths: set[str] = _collect_paths(default_data)

    problems: list[str] = [f"{default_file}: {message}" for message in default_duplicates]
    for language in SupportedLanguage:
        if language is DEFAULT_LANGUAGE:
            continue

        other_file: Path = LOCALES_DIR / language.value / domain_file_name
        if not other_file.exists():
            problems.append(f"{other_file}: file is missing entirely")
            continue

        other_data, other_duplicates = load_locale_json(other_file)
        problems.extend(f"{other_file}: {message}" for message in other_duplicates)

        other_paths: set[str] = _collect_paths(other_data)
        problems.extend(f"{other_file}: missing key '{path}'" for path in sorted(default_paths - other_paths))
        problems.extend(
            f"{other_file}: extra key '{path}' not present in {default_file}" for path in sorted(other_paths - default_paths)
        )

    return problems


def _is_formatted(key: str) -> bool:
    """Whether the texts of a key go through `str.format`."""
    return key.split(".", 1)[0] not in UNFORMATTED_DOMAINS


def _command_names(node: object) -> set[str]:
    """Every name of a command, group or subcommand in a `commands.json` tree."""
    if not isinstance(node, dict):
        return set()
    name: object = node.get("name")
    names: set[str] = {name} if isinstance(name, str) else set()
    for key, value in node.items():
        if key not in ("parameter", "parameters", "choices", "context_menu"):
            names |= _command_names(value)
    return names


def _check_text(key: str, text: object, *, commands: set[str]) -> list[str]:
    """What is wrong with one text of one language."""
    if not isinstance(text, str) and not is_plural(text):
        return [f"'{key}' is no text: {json.dumps(text, ensure_ascii=False)}"]

    problems: list[str] = []
    if isinstance(text, dict):
        if missing := sorted({"one", "other"} - text.keys()):
            problems.append(f"'{key}' has plural forms, but not {', '.join(repr(form) for form in missing)}")
        if len(forms(text)) != len(text):
            problems.append(f"'{key}' has a plural form that is no text")

    for form in forms(text):
        if not form.strip():
            problems.append(f"'{key}' is empty")
        if _is_formatted(key):
            try:
                if "" in placeholders(form):
                    problems.append(f"'{key}' has a placeholder without a name: {{}}")
            except ValueError as error:
                problems.append(f"'{key}' cannot be formatted ({error}); a brace that is meant literally is written twice")
        for reference in _COMMAND_REFERENCE.findall(form):
            for word in reference.split():
                if not _COMMAND_WORD.fullmatch(word):
                    break  # (an argument such as `action:design`, not part of the command's name)
                if word not in commands:
                    problems.append(f"'{key}' mentions `/{reference}`, but there is no command named '{word}'")
                    break
    return list(dict.fromkeys(problems))


def _placeholders_of(text: object) -> list[str] | None:
    """The placeholders of a text in any of its forms, sorted; None if it cannot be read."""
    try:
        return sorted(set().union(*(placeholders(form) for form in forms(text))))
    except ValueError:
        return None


def check_texts() -> list[str]:
    """Check what the texts of every language say, one by one and against the default language.

    Returns:
        list[str]: Human-readable descriptions of every problem, empty if the texts are fine.
    """
    default_texts: dict[str, object] = load_texts(LOCALES_DIR / DEFAULT_LANGUAGE.value)
    problems: list[str] = []
    for language in SupportedLanguage:
        folder: Path = LOCALES_DIR / language.value
        texts: dict[str, object] = load_texts(folder)
        command_file: Path = folder / "commands.json"
        commands: set[str] = _command_names(load_locale_json(command_file)[0]) if command_file.exists() else set()

        for key, text in texts.items():
            problems.extend(f"{folder}: {problem}" for problem in _check_text(key, text, commands=commands))

            if language is DEFAULT_LANGUAGE or key not in default_texts or not _is_formatted(key):
                continue
            ours = _placeholders_of(text)
            theirs = _placeholders_of(default_texts[key])
            if ours is not None and theirs is not None and ours != theirs:
                problems.append(f"{folder}: '{key}' has the placeholders {ours}, {DEFAULT_LANGUAGE.value} has {theirs}")
    return problems


def check_extra_files(domain_files: Sequence[str]) -> list[str]:
    """The files of other languages that the default language has no counterpart of.

    Args:
        domain_files (Sequence[str]): The files of the default language, relative to its folder.

    Returns:
        list[str]: One description per such file.
    """
    problems: list[str] = []
    for language in SupportedLanguage:
        folder: Path = LOCALES_DIR / language.value
        for file in sorted(folder.rglob("*.json")):
            if file.relative_to(folder).as_posix() not in domain_files:
                problems.append(f"{file}: file does not exist for {DEFAULT_LANGUAGE.value}")
    return problems


def check_unregistered_folders() -> list[str]:
    """The language folders nobody reads, because `SupportedLanguage` does not name their language.

    Returns:
        list[str]: One description per such folder.
    """
    registered: set[str] = {language.value for language in SupportedLanguage}
    return [
        f"{folder}: not in SupportedLanguage (core/enums/language.py), so the bot does not load this language"
        for folder in sorted(LOCALES_DIR.glob("*"))
        if folder.name not in registered and any(folder.rglob("*.json"))
    ]


def _layout(text: object) -> list[tuple[int, list[str]]]:
    """What a translation normally keeps: the line breaks and the custom emojis of every form."""
    return [(form.count("\n"), sorted(_CUSTOM_EMOJI.findall(form))) for form in forms(text)]


def find_layout_drift() -> list[str]:
    """The texts whose line breaks or custom emojis differ from the default language.

    Returns:
        list[str]: One warning per such text.
    """
    default_texts: dict[str, object] = load_texts(LOCALES_DIR / DEFAULT_LANGUAGE.value)
    warnings: list[str] = []
    for language in SupportedLanguage:
        if language is DEFAULT_LANGUAGE:
            continue
        for key, text in load_texts(LOCALES_DIR / language.value).items():
            if key in default_texts and _layout(text) != _layout(default_texts[key]):
                warnings.append(
                    f"'{key}' has other line breaks or custom emojis in {language.value} than in {DEFAULT_LANGUAGE.value}"
                )
    return warnings


def _git(*arguments: str) -> str | None:
    """The output of a git command, or None if it fails."""
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", *arguments], capture_output=True, text=True, encoding="utf-8", check=False
    )
    return result.stdout if result.returncode == 0 else None


def _texts_at(ref: str, folder: Path, domain_files: Sequence[str]) -> dict[str, object]:
    """The texts of one language as they were at the git `ref`; a file that did not exist yet adds none."""
    texts: dict[str, object] = {}
    for domain in domain_files:
        content: str | None = _git("show", f"{ref}:./{(folder / domain).as_posix()}")
        if content is not None:
            texts.update(flatten(json.loads(content), domain_of(Path(domain))))
    return texts


def find_one_sided_changes(ref: str, domain_files: Sequence[str]) -> list[str]:
    """The texts that changed in some languages since `ref` but not in the others.

    Args:
        ref (str): A git commit, branch or tag to compare the working tree with.
        domain_files (Sequence[str]): The files to compare, relative to a language folder.

    Returns:
        list[str]: One warning per such text.

    Raises:
        ValueError: If git does not know `ref`.
    """
    if _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is None:
        raise ValueError(f"git knows no commit '{ref}'")

    before: dict[str, dict[str, object]] = {}
    after: dict[str, dict[str, object]] = {}
    for language in SupportedLanguage:
        before[language.value] = _texts_at(ref, LOCALES_DIR / language.value, domain_files)
        after[language.value] = load_texts(LOCALES_DIR / language.value)

    warnings: list[str] = []
    every_key: set[str] = set()
    for texts in after.values():
        every_key.update(texts)
    for key in sorted(every_key):
        known: list[str] = [language for language in after if key in before[language] and key in after[language]]
        changed: list[str] = [language for language in known if before[language][key] != after[language][key]]
        unchanged: list[str] = [language for language in known if language not in changed]
        if changed and unchanged:
            warnings.append(f"'{key}' changed since {ref} in {', '.join(changed)}, not in {', '.join(unchanged)}")
    return warnings


def main(argv: Sequence[str] = ()) -> int:
    """Check every domain found under `locales/<DEFAULT_LANGUAGE>/` for completeness in all other languages.

    Args:
        argv (Sequence[str]): The command line arguments, without the name of the program.

    Returns:
        int: 0 if every language has every text the default language has and all texts are usable, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description="Check the locale files.")
    parser.add_argument("--since", metavar="REF", help="also list texts changed in only one language since this git ref")
    arguments: argparse.Namespace = parser.parse_args(argv)
    tolerate_unprintable()

    default_dir: Path = LOCALES_DIR / DEFAULT_LANGUAGE.value
    domain_files: list[str] = sorted(f.relative_to(default_dir).as_posix() for f in default_dir.rglob("*.json"))
    problems: list[str] = [problem for domain in domain_files for problem in check_domain(domain)]
    problems += check_extra_files(domain_files)
    problems += check_unregistered_folders()
    problems += check_texts()

    warnings: list[str] = find_layout_drift()
    if arguments.since is not None:
        try:
            warnings += find_one_sided_changes(arguments.since, domain_files)
        except ValueError as error:
            problems.append(f"--since: {error}")

    if warnings:
        print(f"{len(warnings)} warning(s):\n")
        for warning in warnings:
            print(f"  {warning}")
        print()

    if not problems:
        print(f"OK - {len(domain_files)} domain(s) fully translated for every supported language.")
        return 0

    print(f"Found {len(problems)} translation problem(s):\n")
    for problem in problems:
        print(f"  {problem}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
