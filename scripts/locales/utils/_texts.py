"""Helpers of the locale checks: load the texts and read their `{placeholders}`."""

import io
import string
import sys
from pathlib import Path

from scripts.locales.utils._locale_json import load_locale_json

# The plural categories of CLDR. A dict made of these keys only is one text with several forms.
PLURAL_CATEGORIES: frozenset[str] = frozenset({"zero", "one", "two", "few", "many", "other"})


def is_plural(node: object) -> bool:
    """Whether a node of a locale tree is one text with several plural forms."""
    return isinstance(node, dict) and bool(node) and node.keys() <= PLURAL_CATEGORIES


def domain_of(relative: Path) -> str:
    """The first part of the keys of a locale file, as `core.i18n.catalog` builds it.

    Args:
        relative (Path): The file, relative to its language folder, e.g. `builder/embed.json`.

    Returns:
        str: The dotted domain, e.g. "builder.embed". A file named like its folder (`builder/builder.json`) holds what
            the folder's files share, so its domain is the folder itself.
    """
    parts: list[str] = list(relative.with_suffix("").parts)
    if len(parts) > 1 and parts[-1] == parts[-2]:
        parts.pop()
    return ".".join(parts)


def flatten(node: object, prefix: str) -> dict[str, object]:
    """Every text below `node` by its dotted key. A pluralized text stays one entry with its forms as a dict."""
    if not isinstance(node, dict) or is_plural(node):
        return {prefix: node}

    texts: dict[str, object] = {}
    for key, value in node.items():
        texts.update(flatten(value, f"{prefix}.{key}" if prefix else key))
    return texts


def load_texts(language_dir: Path) -> dict[str, object]:
    """Every text of one language by the key the code asks for it with.

    Args:
        language_dir (Path): The folder of the language, e.g. `locales/de`.

    Returns:
        dict[str, object]: Dotted key -> the text, or the dict of its plural forms.
    """
    texts: dict[str, object] = {}
    for file in sorted(language_dir.rglob("*.json")):
        data, _ = load_locale_json(file)
        texts.update(flatten(data, domain_of(file.relative_to(language_dir))))
    return texts


def forms(text: object) -> list[str]:
    """The strings of a text: itself, or each of its plural forms."""
    if isinstance(text, str):
        return [text]
    if isinstance(text, dict):
        return [form for form in text.values() if isinstance(form, str)]
    return []


def placeholders(text: str) -> set[str]:
    """The names `str.format` asks for when it formats `text`.

    Args:
        text (str): A text of the catalog.

    Returns:
        set[str]: E.g. {"name"} for "Hi {name}" and for "{name.upper}"; "" for a positional `{}`.

    Raises:
        ValueError: If `str.format` could not read the text at all (a single brace).
    """
    names: set[str] = set()
    for _, field, specification, _ in string.Formatter().parse(text):
        if field is None:
            continue
        name: str = field.split(".")[0].split("[")[0]
        names.add("" if name.isdigit() else name)
        names |= placeholders(specification or "")  # (`{value:{width}}` asks for `width` too)
    return names


def visible_length(text: str) -> int:
    """How long `text` is at least once formatted: its length without the placeholders."""
    try:
        return sum(len(literal) for literal, _, _, _ in string.Formatter().parse(text))
    except ValueError:
        return len(text)  # (broken braces: the completeness check reports them)


def tolerate_unprintable() -> None:
    """Never let a report die on an emoji the console's encoding lacks (a redirected Windows console is cp1252)."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
