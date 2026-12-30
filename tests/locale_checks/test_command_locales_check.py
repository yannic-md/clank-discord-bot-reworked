import io
import json
import sys
from pathlib import Path

import pytest

from scripts.locales import check_command_locales
from scripts.locales.check_command_locales import check_file

# noinspection PyProtectedMember
from scripts.locales.utils._texts import tolerate_unprintable


def violations(tmp_path: Path, tree: object) -> list[str]:
    """What the check says about a `commands.json` with this content."""
    file: Path = tmp_path / "de" / "commands.json"
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(tree), encoding="utf-8")
    return [f"{violation.path}: {violation.message}" for violation in check_file(file)]


def command(name: str, **extra: object) -> dict[str, object]:
    return {"name": name, "description": "Does something.", **extra}


def test_sound_commands_pass(tmp_path):
    tree = {
        "one": {"group": command("language"), "show": command("show"), "set": command("set", parameter=command("to"))},
        "two": {"group": command("bot-language"), "show": command("show"), "set": command("set", parameter=command("to"))},
        "builder": {"embed": command("embed"), "container": command("container")},
        "templates": command("templates", choices={"a": "Search", "b": "Export"}, parameters={"x": command("action")}),
        "menu": {"context_menu": {"message": {"edit": {"name": "Edit"}}, "user": {"edit": {"name": "Edit"}}}},
    }

    assert violations(tmp_path, tree) == []


@pytest.mark.parametrize(
    ("choices", "problem"),
    [
        ({"a": "x" * 101}, "choices.a: choice name must be a text of 1-100 characters"),
        ({"a": ""}, "choices.a: choice name must be a text of 1-100 characters"),
        ({"a": 1}, "choices.a: choice name must be a text of 1-100 characters"),
        ({str(n): f"choice {n}" for n in range(26)}, "choices: 26 choices, Discord allows at most 25"),
        ({"a": "Same", "b": "Same"}, "choices share the name 'Same'"),
    ],
)
@pytest.mark.parametrize("nested", [False, True])
def test_choices_are_checked(tmp_path, choices, problem, nested):
    offered = {"parameters": {"action": command("action", choices=choices)}} if nested else {"choices": choices}

    found = violations(tmp_path, {"templates": command("templates", **offered)})

    assert len(found) == 1
    assert problem in found[0]


@pytest.mark.parametrize(
    ("tree", "problem"),
    [
        ({"a": command("chat"), "b": command("chat")}, "de.a, de.b: commands share the name 'chat'"),
        ({"a": {"group": command("chat")}, "b": {"deep": command("chat")}}, "commands share the name 'chat'"),
        (
            {"a": {"group": command("language"), "show": command("set"), "set": command("set")}},
            "de.a.show, de.a.set: subcommands share the name 'set'",
        ),
        (
            {"a": command("chat", parameters={"x": command("action"), "y": command("action")})},
            "parameters share the name 'action'",
        ),
        (
            {"a": {"group": command("g"), "s": command("s", parameters={"x": command("p"), "y": command("p")})}},
            "parameters share the name 'p'",
        ),
        (
            {"a": {"context_menu": {"message": {"edit": {"name": "Edit"}, "delete": {"name": "Edit"}}}}},
            "message context menus share the name 'Edit'",
        ),
        ({"a": {"name": 7, "description": "x"}}, "de.a: name must be a text, got 7"),
        ({"a": {"name": "chat", "description": None}}, "de.a: description must be a text, got null"),
    ],
)
def test_names_that_collide_or_are_no_text_are_reported(tmp_path, tree, problem):
    found = violations(tmp_path, tree)

    assert any(problem in violation for violation in found), found


def test_the_script_prints_violations_and_fails(tmp_path, monkeypatch, capsys):
    violations(tmp_path, {"a": command("Chat")})
    monkeypatch.setattr(check_command_locales, "LOCALES_DIR", tmp_path)

    assert check_command_locales.main() == 1
    assert "must be all lower-case" in capsys.readouterr().out


def test_an_emoji_cannot_break_a_report_on_a_cp1252_console(monkeypatch):
    buffer = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(buffer, encoding="cp1252"))

    tolerate_unprintable()
    print("name '🔒 Chat'")
    sys.stdout.flush()

    assert b"\\U0001f512" in buffer.getvalue()
