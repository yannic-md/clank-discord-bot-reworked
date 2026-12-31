from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.db.repositories.global_chat.user_repository import UserSettings
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.sanitize import message_text
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.entrypoints.commands.design_choice.design import sample_message
from features.global_chat.message_flow.rebuild import Rebuilder
from tests.global_chat.flow_support import World, shown_text
from tests.global_chat.runtime_support import connect, make_runtime

ENGLISH = SupportedLanguage.ENGLISH
BOB, CARL, ROLE, CHANNEL = 100000000000000006, 100000000000000007, 100000000000000008, 100000000000000009


def _sent(payload: object) -> str:
    """Every text and address of what a server is sent."""
    assert isinstance(payload, OutgoingMessage) and payload.view is not None
    return str(payload.view.to_components())


async def test_a_message_goes_out_with_the_nickname_and_without_the_profile_link(world: World) -> None:
    world.server(1, ENGLISH, MessageDesign.CONTAINER)
    world.runtime.preferences.settings[5] = UserSettings(5, nickname="Night Owl", profile_link=False)

    jobs = await world.say("hello there")

    shown = _sent(jobs[1].payload)
    assert "Night Owl" in shown and "`alice`" in shown  # (who sent it is always said)
    assert "Alice" not in shown and "discord.com/users" not in shown


async def test_a_mentioned_user_with_a_nickname_is_named_by_it(world: World) -> None:
    world.server(1, ENGLISH, MessageDesign.CONTAINER)
    world.runtime.preferences.settings[BOB] = UserSettings(BOB, nickname="Bobby")

    jobs = await world.say(f"hi <@{BOB}>", mentions=[SimpleNamespace(id=BOB, bot=False)])

    assert "hi @Bobby" in shown_text(jobs[1].payload)


async def test_an_edit_shows_the_nickname_the_author_has_now(world: World) -> None:
    world.server(1, ENGLISH, MessageDesign.CONTAINER)
    await world.say("before")
    world.runtime.preferences.settings[5] = UserSettings(5, nickname="Night Owl")

    jobs = await world.change("edit_own", "after")

    assert "Night Owl" in shown_text(jobs[1].payload) and "after" in shown_text(jobs[1].payload)


async def test_a_user_who_is_not_known_is_shown_with_their_nickname_and_never_named_by_it_as_account() -> None:
    runtime = make_runtime()
    runtime.preferences.settings[5] = UserSettings(5, nickname="Night Owl")
    client = MagicMock()
    client.get_user.return_value = None
    client.fetch_user = AsyncMock(return_value=None)
    rebuilder = Rebuilder(client, runtime.registry, runtime.stats, preferences=runtime.preferences)

    author = await rebuilder.author(5, fetch=False)

    assert (author.name, author.username) == ("Night Owl", "?")


async def test_the_preview_of_a_design_shows_the_admin_as_the_chat_would() -> None:
    runtime = make_runtime()
    runtime.avatars.picture_of = AsyncMock(return_value=None)
    runtime.preferences.settings[5] = UserSettings(5, nickname="Night Owl", profile_link=False)
    user = MagicMock()
    user.id, user.name, user.global_name = 5, "alice_01", "Alice"

    message = await sample_message(runtime, connect(runtime, 1, 10, language=ENGLISH), user)

    assert (message.author.name, message.author.username) == ("Night Owl", "alice_01")
    assert message.author.nicknamed and not message.author.profile_link


def test_who_switched_the_mention_messages_off_is_not_told() -> None:
    runtime = make_runtime()
    runtime.preferences.settings[6] = UserSettings(6, mention_dm=False)

    allowed: list[bool] = [all(check(recipient, 5) for check in runtime.notifier.filters) for recipient in (6, 7)]

    assert allowed == [False, True]


def _message(content: str, **found: Any) -> Any:
    """A message with mentions; `found` is what the server knows of members, roles and channels by their ID."""
    members: dict[int, Any] = found.get("members", {})
    roles: dict[int, Any] = found.get("roles", {})
    channels: dict[int, Any] = found.get("channels", {})
    guild = SimpleNamespace(get_member=members.get, get_role=roles.get, get_channel_or_thread=channels.get)
    mentions: list[Any] = found.get("mentions", [])
    return SimpleNamespace(content=content, clean_content="untouched", guild=guild, mentions=mentions, role_mentions=[])


def test_without_a_nickname_discord_resolves_the_mentions() -> None:
    assert message_text(_message(f"<@{BOB}>")) == "untouched"
    assert message_text(_message(f"<@{BOB}>"), {}) == "untouched"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (f"<@{BOB}> and <@!{BOB}>", "@Bobby and @Bobby"),
        (f"<@{CARL}>", "@Carl"),
        (f"<@{ROLE}> <@&{ROLE}> <@&{CARL}>", "@deleted-user @Mods @deleted-role"),
        (f"<#{CHANNEL}> <#{CARL}>", "#general #deleted-channel"),
        (f"@everyone <@{BOB}> <@5>", "@\u200beveryone @Bobby @user"),
    ],
    ids=["nickname", "another member", "roles", "channels", "nobody is pinged"],
)
def test_with_a_nickname_the_other_mentions_read_as_discord_shows_them(content: str, expected: str) -> None:
    message = _message(
        content,
        members={CARL: SimpleNamespace(display_name="Carl")},
        roles={ROLE: SimpleNamespace(name="Mods")},
        channels={CHANNEL: SimpleNamespace(name="general")},
    )

    assert message_text(message, {BOB: "Bobby"}) == expected


def test_a_mentioned_user_who_is_no_member_is_found_among_the_mentions() -> None:
    message = _message(f"<@{CARL}>", mentions=[SimpleNamespace(id=CARL, display_name="Gone Carl")])

    assert message_text(message, {BOB: "Bobby"}) == "@Gone Carl"
