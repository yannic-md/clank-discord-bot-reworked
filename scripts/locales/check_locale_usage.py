"""Check that the texts fit the code that shows them.

For example: the code asks for a text that does not exist, forgets a `{placeholder}` or puts a too long text on a button.
Unused texts are only a warning. The bot is not started, its code is only read.

Run: python -m scripts.locales.check_locale_usage
"""

import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.enums.language import SupportedLanguage
from scripts.locales.utils._code_scan import DATA_SLOTS, Key, Member, Project, Scan, Slot, Written, literal, pattern
from scripts.locales.utils._texts import forms, is_plural, load_texts, placeholders, tolerate_unprintable, visible_length

ROOT = Path(".")

# Three letters in a row are a word somebody has to translate; emojis, numbers and punctuation are not.
_WORD = re.compile(r"[^\W\d_]{3,}")


@dataclass
class Report:
    """What the check found."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requests: int = 0
    components: int = 0


class _Catalog:
    """The texts of every language, looked up by the patterns of the scan."""

    def __init__(self, locales_dir: Path) -> None:
        """Load the texts of every language below `locales_dir`."""
        self.languages: dict[str, dict[str, object]] = {
            language.value: load_texts(locales_dir / language.value) for language in SupportedLanguage
        }
        self._matches: dict[tuple[str, str], list[str]] = {}

    def matching(self, language: str, key: Key, *, across_dots: bool) -> list[str] | None:
        """The keys of `language` a request may mean; None if the source says too little about it to tell."""
        exact: str | None = literal(key.parts)
        if exact is not None:
            return [exact] if exact in self.languages[language] else []
        expression: re.Pattern[str] | None = pattern(key.parts, across_dots=across_dots)
        if expression is None:
            return None
        cached: tuple[str, str] = (language, expression.pattern)
        if cached not in self._matches:
            self._matches[cached] = [name for name in self.languages[language] if expression.fullmatch(name)]
        return self._matches[cached]


def _shown(key: Key) -> str:
    """A key as it reads in a report: what is only known at runtime as `*`."""
    return "".join(part if isinstance(part, str) else "*" for part in key.parts)


def _check_missing(catalog: _Catalog, keys: list[Key]) -> list[str]:
    """Every request needs a text in every language."""
    errors: list[str] = []
    for key in keys:
        missing: list[str] = [
            language for language in catalog.languages if catalog.matching(language, key, across_dots=True) == []
        ]
        if missing:
            errors.append(f"{key.origin}: no text for key '{_shown(key)}' in {', '.join(missing)}")
    return errors


def _check_members(catalog: _Catalog, keys: list[Key]) -> list[str]:
    """Every member of an enum that names texts needs one.

    A member may well have no text in one family (an `if` keeps it out of that screen), so only a member without a text in
    *any* family of its enum is reported, and only where most members have one - which is what a newly added member looks
    like.
    """
    families: dict[tuple[str, tuple[str, ...]], dict[str, str]] = {}  # enum -> shown pattern -> where
    patterns: dict[tuple[str, tuple[str, ...]], list[tuple[Key, int]]] = {}
    for key in keys:
        for position, part in enumerate(key.parts):
            if isinstance(part, Member):
                patterns.setdefault((part.enum, part.values), []).append((key, position))
                families.setdefault((part.enum, part.values), {}).setdefault(_shown(key), key.origin)

    errors: list[str] = []
    for (enum, values), asking in patterns.items():
        for language in catalog.languages:
            absent: list[str] = [
                value
                for value in values
                if not any(
                    catalog.matching(
                        language, replace(key, parts=(*key.parts[:at], value, *key.parts[at + 1 :])), across_dots=False
                    )
                    != []
                    for key, at in asking
                )
            ]
            if len(absent) * 2 >= len(values):
                continue  # (only some members are meant to have a text, so another one without is no surprise)
            listed: str = ", ".join(f"'{family}'" for family in sorted(families[enum, values]))
            where: str = next(iter(families[enum, values].values()))
            errors += [f"{where}: {enum} '{value}' has no text in {language} (asked for as {listed})" for value in absent]
    return errors


def _check_arguments(catalog: _Catalog, keys: list[Key]) -> list[str]:
    """The placeholders and plural forms of every text against what its requests pass.

    A request with a key written out has to pass everything itself. A key with a part known only at runtime stands for a
    family of texts, and which of them one branch of the code means is not told: a text is only reported if *no* request
    that may mean it passes what it asks for.
    """
    errors: list[str] = []
    for language, texts in catalog.languages.items():
        requests: dict[str, list[Key]] = {}
        for key in keys:
            for name in catalog.matching(language, key, across_dots=False) or []:
                requests.setdefault(name, []).append(key)

        for name, asking in requests.items():
            text: object = texts[name]
            try:
                wanted: set[str] = set().union(*(placeholders(form) for form in forms(text)))
            except ValueError:
                wanted = set()  # (broken braces: the completeness check reports them)

            counted: bool = any(key.counted for key in asking)
            passed: set[str] = set().union(*(_given(key) for key in asking))
            unknown: bool = any(not key.known for key in asking)
            for key in asking:
                written_out: bool = literal(key.parts) is not None
                if is_plural(text) and not (key.counted if written_out else counted):
                    errors.append(f"{key.origin}: '{name}' ({language}) has plural forms, but no count is passed")
                    continue
                if not key.formatted or (not key.known if written_out else unknown):
                    continue
                if absent := sorted(wanted - (_given(key) if written_out else passed)):
                    listed: str = ", ".join(f"{{{placeholder}}}" for placeholder in absent)
                    errors.append(f"{key.origin}: '{name}' ({language}) asks for {listed}, which the code does not pass")
    return errors


def _given(key: Key) -> set[str]:
    """What a request fills into a text."""
    return set(key.variables) | ({"count"} if key.counted else set())


def _check_lengths(catalog: _Catalog, slots: list[Slot]) -> list[str]:
    """Every text has to fit the component it is shown in, together with what the code writes around it."""
    errors: list[str] = []
    for slot in slots:
        written: int = sum(len(part) for part in slot.value if isinstance(part, str))
        keys: list[Key] = [part for part in slot.value if isinstance(part, Key)]
        if not keys and written > slot.limit:
            errors.append(f"{slot.origin}: {slot.component} takes {slot.limit} characters, the code writes {written}")

        for key in keys:
            for language, texts in catalog.languages.items():
                for name in catalog.matching(language, key, across_dots=False) or []:
                    length: int = written + max((visible_length(form) for form in forms(texts[name])), default=0)
                    if length > slot.limit:
                        errors.append(
                            f"{slot.origin}: '{name}' ({language}) is at least {length} characters long, "
                            f"{slot.component} takes {slot.limit}"
                        )
    return errors


def _check_written_texts(slots: list[Slot]) -> list[str]:
    """A component must not show words typed into the code."""
    errors: list[str] = []
    for slot in slots:
        argument: str = slot.component.rsplit(".", 1)[1]
        if not slot.literal_checked or argument in DATA_SLOTS or any(isinstance(part, Key) for part in slot.value):
            continue
        text: str = "".join(part for part in slot.value if isinstance(part, str))
        typed: str = " ".join(part for part in slot.value if isinstance(part, Written))  # (not out of a constant)
        if _WORD.search(typed):
            errors.append(f"{slot.origin}: {slot.component} shows {text!r}, which is not in the locale files")
    return errors


def _unused(catalog: _Catalog, keys: list[Key], constants: set[str]) -> list[str]:
    """The texts no request and no string of the source leads to."""
    default: str = next(iter(catalog.languages))
    used: set[str] = set()
    for key in keys:
        used.update(catalog.matching(default, key, across_dots=True) or [])
    # a key may travel as data (returned, stored, passed to a method of an object): the whole key, or its tail
    tails: tuple[str, ...] = tuple(f".{constant}" for constant in constants if "." in constant)
    return [
        f"'{name}' is not asked for anywhere"
        for name in sorted(catalog.languages[default])
        if name not in used and name not in constants and not (tails and name.endswith(tails))
    ]


def check(root: Path) -> Report:
    """Check the locale files below `root` against the source below `root`.

    Args:
        root (Path): The folder of the project.

    Returns:
        Report: The errors and warnings found.
    """
    project = Project(root)
    scan: Scan = project.scan()
    catalog = _Catalog(root / "locales")

    errors: list[str] = _check_missing(catalog, scan.keys)
    errors += _check_members(catalog, scan.keys)
    errors += _check_arguments(catalog, scan.keys)
    errors += _check_lengths(catalog, scan.slots)
    errors += _check_written_texts(scan.slots)
    return Report(
        errors=list(dict.fromkeys(errors)),
        warnings=_unused(catalog, scan.keys, project.string_constants()),
        requests=len(scan.keys),
        components=len(scan.slots),
    )


def main() -> int:
    """Check the project in the working directory and print the report.

    Returns:
        int: 0 if there is no error (warnings do not count), 1 otherwise (suitable as a CI exit code).
    """
    tolerate_unprintable()
    report: Report = check(ROOT)

    if report.warnings:
        print(f"{len(report.warnings)} warning(s):\n")
        for warning in report.warnings:
            print(f"  {warning}")
        print()

    if not report.errors:
        print(
            f"OK - checked {report.requests} key request(s) and {report.components} component text(s) "
            "against the locale files."
        )
        return 0

    print(f"Found {len(report.errors)} problem(s) between code and locale files:\n")
    for error in report.errors:
        print(f"  {error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
