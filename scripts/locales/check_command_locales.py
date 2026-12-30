"""Check that the slash command texts follow Discord's rules.

It reads `locales/*/commands.json` and reports names or descriptions that are too long, forbidden characters, too many
parameters or choices and duplicate names. Discord would refuse to register such commands.

Run: python -m scripts.locales.check_command_locales
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from core.discord_api.limits import (
    MAX_CONTEXT_MENU_MESSAGE_COMMANDS,
    MAX_CONTEXT_MENU_NAME,
    MAX_CONTEXT_MENU_USER_COMMANDS,
    MAX_SELECT_ITEMS,
    MAX_SLASH_CHOICE_NAME,
    MAX_SLASH_DESCRIPTION,
    MAX_SLASH_NAME,
    MAX_SLASH_PARAMETER_DESCRIPTION,
    MAX_SLASH_PARAMETER_LIMIT,
    MAX_SLASH_PARAMETER_NAME,
)
from scripts.locales.utils._locale_json import load_locale_json
from scripts.locales.utils._texts import tolerate_unprintable

LOCALES_DIR = Path("locales")

# Mirrors Discord's actual slash-command name rule: 1-32 word characters
# (Unicode-aware, so German umlauts are fine), hyphens or underscores.
NAME_PATTERN = re.compile(r"^[-_\w]{1," + str(MAX_SLASH_NAME) + r"}$")


@dataclass(frozen=True)
class Violation:
    """A single limit violation found in a locale file."""

    file: Path
    path: str
    message: str


def _check_name(value: str, *, is_parameter: bool, file: Path, path: str) -> list[Violation]:
    """Validate a command/group/parameter name against length and character-set limits."""
    limit: int = MAX_SLASH_PARAMETER_NAME if is_parameter else MAX_SLASH_NAME
    violations: list[Violation] = []

    if not 1 <= len(value) <= limit:
        violations.append(Violation(file, path, f"name {value!r} must be 1-{limit} characters, got {len(value)}"))
        return violations
    if not NAME_PATTERN.match(value):
        violations.append(
            Violation(file, path, f"name {value!r} contains characters Discord disallows (only letters, digits, '-', '_')")
        )
    elif value != value.lower():
        violations.append(Violation(file, path, f"name {value!r} must be all lower-case"))

    return violations


def _check_description(value: str, *, is_parameter: bool, file: Path, path: str) -> list[Violation]:
    """Validate a command/group/parameter description against its length limit."""
    limit: int = MAX_SLASH_PARAMETER_DESCRIPTION if is_parameter else MAX_SLASH_DESCRIPTION

    if not 1 <= len(value) <= limit:
        return [Violation(file, path, f"description must be 1-{limit} characters, got {len(value)}")]
    return []


def _count_parameters(value: dict[str, object]) -> int:
    """Count the parameters held by a "parameter"/"parameters" node's value.

    The value is either a single {name, description} pair (one parameter,
    detected by it having its own "name" or "description" key) or a dict of
    {parameter_id: {name, description}, ...} (one parameter per entry).
    """
    if "name" in value or "description" in value:
        return 1
    return len(value)


def _check_parameter_count(node: dict[str, object], *, file: Path, path: str) -> list[Violation]:
    """Validate the number of parameters declared directly on a command node."""
    count: int = 0
    for key in ("parameter", "parameters"):
        value = node.get(key)
        if isinstance(value, dict):
            count += _count_parameters(value)

    if count > MAX_SLASH_PARAMETER_LIMIT:
        return [Violation(file, path, f"{count} parameters declared, Discord allows at most {MAX_SLASH_PARAMETER_LIMIT}")]
    return []


# Listed as `context_menu.message.<id>.name` / `context_menu.user.<id>.name`. Unlike slash commands their name may have
# upper case letters and spaces, and they have no description.
CONTEXT_MENU_LIMITS: dict[str, int] = {
    "user": MAX_CONTEXT_MENU_USER_COMMANDS,
    "message": MAX_CONTEXT_MENU_MESSAGE_COMMANDS,
}


def _context_menus(node: object, *, path: str) -> list[tuple[str, str, object]]:
    """Every entry below a `context_menu` key of the tree: its type, its path and its value."""
    found: list[tuple[str, str, object]] = []
    if not isinstance(node, dict):
        return found

    for key, value in node.items():
        if key != "context_menu":
            found += _context_menus(value, path=f"{path}.{key}")
        elif isinstance(value, dict):
            for kind, entries in value.items():
                if isinstance(entries, dict):
                    found += [(kind, f"{path}.{key}.{kind}.{entry_id}", entry) for entry_id, entry in entries.items()]
                else:
                    found.append((kind, f"{path}.{key}.{kind}", entries))
    return found


def _check_context_menus(data: object, *, file: Path) -> list[Violation]:
    """Validate the context menu entries: the name, no description, and how many there are of each type."""
    violations: list[Violation] = []
    counts: dict[str, int] = dict.fromkeys(CONTEXT_MENU_LIMITS, 0)

    for kind, path, entry in _context_menus(data, path=file.parent.name):
        if kind not in CONTEXT_MENU_LIMITS:
            violations.append(
                Violation(file, path, f"type {kind!r} is unknown, a context menu works on 'user' or 'message'")
            )
            continue

        counts[kind] += 1
        name: object = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not 1 <= len(name) <= MAX_CONTEXT_MENU_NAME:
            violations.append(Violation(file, path, f"name must be a text of 1-{MAX_CONTEXT_MENU_NAME} characters"))
        if isinstance(entry, dict) and "description" in entry:
            violations.append(Violation(file, path, "a context menu has no description"))

    for kind, count in counts.items():
        if count > CONTEXT_MENU_LIMITS[kind]:
            violations.append(
                Violation(
                    file,
                    f"{file.parent.name}.context_menu.{kind}",
                    f"{count} {kind} context menus, Discord allows at most {CONTEXT_MENU_LIMITS[kind]}",
                )
            )
    return violations


def _duplicates(named: list[tuple[str, str]], *, what: str, file: Path) -> list[Violation]:
    """A violation for every name that several of `named` ((path, name) pairs) have."""
    paths: dict[str, list[str]] = {}
    for path, name in named:
        paths.setdefault(name, []).append(path)
    return [
        Violation(file, ", ".join(found), f"{what} share the name {name!r}, Discord registers only one of them")
        for name, found in paths.items()
        if len(found) > 1
    ]


def _check_choices(choices: dict[str, object], *, file: Path, path: str) -> list[Violation]:
    """Validate the names of the choices of a parameter: their length, their number and that they differ."""
    violations: list[Violation] = []
    named: list[tuple[str, str]] = []
    for value, name in choices.items():
        if not isinstance(name, str) or not 1 <= len(name) <= MAX_SLASH_CHOICE_NAME:
            violations.append(
                Violation(file, f"{path}.{value}", f"choice name must be a text of 1-{MAX_SLASH_CHOICE_NAME} characters")
            )
        else:
            named.append((f"{path}.{value}", name))

    if len(choices) > MAX_SELECT_ITEMS:
        violations.append(Violation(file, path, f"{len(choices)} choices, Discord allows at most {MAX_SELECT_ITEMS}"))
    return violations + _duplicates(named, what="choices", file=file)


def _named_nodes(entries: dict[str, object], *, path: str) -> list[tuple[str, str, dict[str, object]]]:
    """The entries that have a name of their own: their path, their name and the node."""
    found: list[tuple[str, str, dict[str, object]]] = []
    for key, node in entries.items():
        if isinstance(node, dict) and isinstance(name := node.get("name"), str):
            found.append((f"{path}.{key}", name, node))
    return found


def _parameters(node: dict[str, object], *, path: str) -> list[tuple[str, str]]:
    """The (path, name) of every parameter declared on a command node."""
    found: list[tuple[str, str]] = []
    for key in ("parameter", "parameters"):
        value: object = node.get(key)
        if not isinstance(value, dict):
            continue
        single: object = value.get("name")
        if isinstance(single, str):
            found.append((f"{path}.{key}", single))
        else:
            found += [(where, label) for where, label, _ in _named_nodes(value, path=f"{path}.{key}")]
    return found


def _check_unique_names(data: object, *, file: Path) -> list[Violation]:
    """Validate that no two commands, subcommands of a group or parameters of a command have the same name.

    A node with a `group` key is a command group, its other entries are its subcommands.
    """
    violations: list[Violation] = []
    commands: list[tuple[str, str]] = []

    def visit(node: object, prefix: str) -> None:
        """Sort a node of the tree into commands, groups and plain folders."""
        if not isinstance(node, dict):
            return
        group: object = node.get("group")
        if isinstance(group, dict) and isinstance(group_name := group.get("name"), str):
            commands.append((f"{prefix}.group", group_name))
            subcommands = _named_nodes({k: v for k, v in node.items() if k != "group"}, path=prefix)
            named: list[tuple[str, str]] = [(where, label) for where, label, _ in subcommands]
            violations.extend(_duplicates(named, what="subcommands", file=file))
            for where, _, subcommand in subcommands:
                violations.extend(_duplicates(_parameters(subcommand, path=where), what="parameters", file=file))
        elif isinstance(own := node.get("name"), str):
            commands.append((prefix, own))
            violations.extend(_duplicates(_parameters(node, path=prefix), what="parameters", file=file))
        else:
            for key, value in node.items():
                if key != "context_menu":
                    visit(value, f"{prefix}.{key}")

    visit(data, file.parent.name)
    violations += _duplicates(commands, what="commands", file=file)

    menus: dict[str, list[tuple[str, str]]] = {}
    for kind, path, entry in _context_menus(data, path=file.parent.name):
        if isinstance(entry, dict) and isinstance(name := entry.get("name"), str):
            menus.setdefault(kind, []).append((path, name))
    for kind, entries in menus.items():
        violations += _duplicates(entries, what=f"{kind} context menus", file=file)
    return violations


def _walk(node: object, *, file: Path, path: str, is_parameter: bool) -> list[Violation]:
    """Recursively check every name/description/parameter-count in a locale JSON tree."""
    if not isinstance(node, dict):
        return []

    violations: list[Violation] = []

    name: object = node.get("name")
    if isinstance(name, str):
        violations += _check_name(name, is_parameter=is_parameter, file=file, path=path)
    elif "name" in node and not isinstance(name, dict):
        violations.append(Violation(file, path, f"name must be a text, got {json.dumps(name)}"))

    description: object = node.get("description")
    if isinstance(description, str):
        violations += _check_description(description, is_parameter=is_parameter, file=file, path=path)
    elif "description" in node and not isinstance(description, dict):
        violations.append(Violation(file, path, f"description must be a text, got {json.dumps(description)}"))

    choices: object = node.get("choices")
    if isinstance(choices, dict):
        violations += _check_choices(choices, file=file, path=f"{path}.choices")

    violations += _check_parameter_count(node, file=file, path=path)

    for key, value in node.items():
        if key in ("context_menu", "choices"):
            continue  # (they have rules of their own, see `_check_context_menus` and `_check_choices`)
        nested_is_parameter = is_parameter or key in ("parameter", "parameters")
        violations += _walk(value, file=file, path=f"{path}.{key}", is_parameter=nested_is_parameter)

    return violations


def check_file(file: Path) -> list[Violation]:
    """Load and validate a single `commands.json` locale file.

    Args:
        file (Path): Path to the `commands.json` file to check.

    Returns:
        list[Violation]: Every limit violation found, empty if the file is clean.
    """
    data, duplicate_keys = load_locale_json(file)
    violations: list[Violation] = [Violation(file, "(duplicate key)", message) for message in duplicate_keys]
    violations += _walk(data, file=file, path=file.parent.name, is_parameter=False)
    violations += _check_context_menus(data, file=file)
    violations += _check_unique_names(data, file=file)
    return violations


def main() -> int:
    """Check every `locales/*/commands.json` file and report violations.

    Returns:
        int: 0 if every file satisfies the limits, 1 otherwise (suitable as a CI exit code).
    """
    tolerate_unprintable()
    files: list[Path] = sorted(LOCALES_DIR.glob("*/commands.json"))
    violations: list[Violation] = [violation for file in files for violation in check_file(file)]

    if not violations:
        print(f"OK - checked {len(files)} commands.json file(s), no slash-command limit violations.")
        return 0

    print(f"Found {len(violations)} slash-command translation limit violation(s):\n")
    for violation in violations:
        print(f"  {violation.file}: {violation.path} - {violation.message}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
