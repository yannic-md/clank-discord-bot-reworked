import ast
from pathlib import Path
from typing import Any, cast

import pytest

from features.global_chat.common.sanitize import ZERO_WIDTH_SPACE, neutralise_mentions, ping_only, safe_text

PACKAGE: Path = Path(__file__).resolve().parents[2] / "features" / "global_chat"

SENDING: frozenset[str] = frozenset({"send", "edit", "reply"})
"""The calls that put a text on a server (a webhook is looked at by its own tests: it builds its arguments in a dict)."""

CONTENT: frozenset[str] = frozenset({"content", "view", "embed", "embeds", "attachments"})
"""What makes an `edit` a change of the text (the topic or the archive state of a channel or thread is no text)."""


def _root(node: ast.expr) -> str | None:
    """The name a chain like `interaction.followup.send` starts with (`None` if it starts with a call or something else)."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def unguarded_sends(source: str) -> list[int]:
    """The lines of a source that send or edit a text on a server without saying who may be pinged.

    Skipped: answers to an interaction (they are ephemeral or belong to the person who used the command) and calls whose
    arguments are spread from a dict (`**arguments`: whoever builds the dict is looked at on its own).
    """
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SENDING):
            continue
        names: set[str | None] = {keyword.arg for keyword in node.keywords}
        if None in names or "allowed_mentions" in names or _root(node.func.value) == "interaction":
            continue
        if node.func.attr == "edit" and not node.args and not names & CONTENT:
            continue
        lines.append(node.lineno)
    return lines


def test_every_text_the_bot_puts_on_a_server_says_who_may_be_pinged() -> None:
    found: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        found.extend(f"{path.relative_to(PACKAGE)}:{line}" for line in unguarded_sends(path.read_text(encoding="utf-8")))

    assert found == [], "a message without `allowed_mentions` pings whatever its text says (`@everyone`, a role ...)"


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ("await channel.send('hi')", [1]),
        ("await message.channel.send(view=view, reference=message)", [1]),
        ("await (await client.fetch_user(1)).send(text)", [1]),
        ("await message.edit(view=view)", [1]),
        ("await message.edit(content='x')", [1]),
        ("await channel.send('hi', allowed_mentions=AllowedMentions.none())", []),
        ("await message.edit(view=view, allowed_mentions=none)", []),
        ("await webhook.send(**arguments)", []),
        ("await interaction.followup.send('hi', ephemeral=True)", []),
        ("await channel.edit(topic='hi')", []),
        ("await thread.edit(archived=False, reason='x')", []),
        ("await message.pin(reason='x')", []),
    ],
)
def test_the_watcher_finds_a_message_without_allowed_mentions_and_leaves_the_rest(source: str, lines: list[int]) -> None:
    assert unguarded_sends(source) == lines


@pytest.mark.parametrize("spelling", ["@everyone", "@here", "@Everyone", "@HERE", "@EveryOne"])
def test_everyone_and_here_have_no_ping_whatever_the_case(spelling: str) -> None:
    harmless = f"@{ZERO_WIDTH_SPACE}{spelling[1:]}"

    assert neutralise_mentions(spelling) == harmless
    assert safe_text(f"look {spelling}!") == f"look {harmless}!"


def test_a_message_that_talks_to_one_user_may_ping_that_user_and_nobody_else() -> None:
    allowed = ping_only(5)

    assert cast(dict[str, Any], allowed.to_dict()) == {"parse": [], "users": [5]}
    assert not allowed.everyone and allowed.roles is False and allowed.replied_user is False
