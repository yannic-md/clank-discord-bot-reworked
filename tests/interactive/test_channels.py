from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ChannelType, ClientException, Forbidden, Member, NotFound, TextChannel, Thread

from core.enums.language import SupportedLanguage
from features.misc.builder.channels import TARGET_CHANNEL_TYPES, can_post_in, find_channel
from features.misc.builder.interactive.editor.action_screens import channel_select
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload
from features.misc.builder.interactive.runtime.executor import ClickContext, execute_actions
from tests.interactive.fakes import FakeMember, FakeRole

LANGUAGE = SupportedLanguage.ENGLISH
THREAD_TYPES = {ChannelType.public_thread, ChannelType.private_thread, ChannelType.news_thread}


def _thread(*, view: bool = True, send: bool = False, send_in_threads: bool = True) -> MagicMock:
    thread = MagicMock(spec=Thread)
    thread.id = 9
    thread.mention = "<#9>"
    thread.send = AsyncMock()
    thread.permissions_for.return_value = SimpleNamespace(
        view_channel=view, send_messages=send, send_messages_in_threads=send_in_threads
    )
    return thread


def _not_found() -> NotFound:
    return NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Channel")


# ------------------------------------------------------------------ the picker


def test_every_kind_of_thread_can_be_picked() -> None:
    assert set(TARGET_CHANNEL_TYPES) >= THREAD_TYPES
    assert {ChannelType.text, ChannelType.news} <= set(TARGET_CHANNEL_TYPES)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_channel_picker_of_a_channel_message_lists_threads(language: SupportedLanguage) -> None:
    picker = channel_select(language, Action(ActionType.SEND_CHANNEL))

    assert set(picker.channel_types) >= THREAD_TYPES


# ------------------------------------------------------------------ who may write where


def test_a_thread_is_judged_by_the_permission_for_threads() -> None:
    member = MagicMock(spec=Member)

    assert can_post_in(_thread(send=False, send_in_threads=True), member)  # only the parent forbids writing
    assert not can_post_in(_thread(send=True, send_in_threads=False), member)  # only threads are forbidden
    assert not can_post_in(_thread(view=False), member)


def test_a_normal_channel_is_judged_by_the_permission_to_send() -> None:
    channel = MagicMock(spec=TextChannel)
    channel.permissions_for.return_value = SimpleNamespace(
        view_channel=True, send_messages=True, send_messages_in_threads=False
    )
    member = MagicMock(spec=Member)
    assert can_post_in(channel, member)

    channel.permissions_for.return_value = SimpleNamespace(
        view_channel=True, send_messages=False, send_messages_in_threads=True
    )
    assert not can_post_in(channel, member)


def test_a_thread_whose_parent_is_unknown_cannot_be_written_in() -> None:
    thread = _thread()
    thread.permissions_for.side_effect = ClientException("Parent channel not found")

    assert not can_post_in(thread, MagicMock(spec=Member))


# ------------------------------------------------------------------ finding it again


async def test_a_cached_channel_is_used_as_it_is() -> None:
    channel = MagicMock()
    guild = SimpleNamespace(get_channel_or_thread=lambda channel_id: channel, fetch_channel=AsyncMock())

    assert await find_channel(guild, 7) is channel  # type: ignore[arg-type]
    guild.fetch_channel.assert_not_awaited()


async def test_an_archived_thread_is_asked_for_because_it_is_not_cached() -> None:
    thread = _thread()
    guild = SimpleNamespace(get_channel_or_thread=lambda channel_id: None, fetch_channel=AsyncMock(return_value=thread))

    assert await find_channel(guild, 9) is thread  # type: ignore[arg-type]
    guild.fetch_channel.assert_awaited_once_with(9)


@pytest.mark.parametrize("error", [_not_found(), Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Access")])
async def test_a_channel_that_does_not_exist_or_cannot_be_seen_is_none(error: Exception) -> None:
    guild = SimpleNamespace(get_channel_or_thread=lambda channel_id: None, fetch_channel=AsyncMock(side_effect=error))

    assert await find_channel(guild, 404) is None  # type: ignore[arg-type]


# ------------------------------------------------------------------ the click


def _click(thread: MagicMock, *, cached: bool) -> ClickContext:
    bot = FakeMember(id=99, roles=[FakeRole(60, position=10)], permissions=("manage_roles",))
    guild: Any = SimpleNamespace(
        me=bot,
        get_role=lambda role_id: None,
        name="Clank HQ",
        get_channel_or_thread=lambda channel_id: thread if cached and channel_id == 9 else None,
        fetch_channel=AsyncMock(return_value=thread),
    )
    member = MagicMock(spec=Member)
    member.id = 5
    member.mention = "<@5>"
    member.display_name = "Yannic"
    member.roles = []
    member.guild = guild
    interaction = MagicMock()
    interaction.guild = guild
    interaction.channel = SimpleNamespace(mention="<#1>")
    interaction.followup.send = AsyncMock()
    return ClickContext(interaction, member, LANGUAGE)


async def test_a_message_is_posted_in_an_archived_thread() -> None:
    thread = _thread()
    click = _click(thread, cached=False)

    await execute_actions(
        click,
        [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=9)],
        reason="test",
        restricted=False,
    )

    thread.send.assert_awaited_once()
    guild: Any = click.interaction.guild
    guild.fetch_channel.assert_awaited_once_with(9)


async def test_no_message_is_posted_in_a_thread_the_bot_may_not_write_in() -> None:
    thread = _thread(send=True, send_in_threads=False)  # it may write in the parent, but not in threads
    click = _click(thread, cached=True)

    result = await execute_actions(
        click,
        [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=9)],
        reason="test",
        restricted=False,
    )

    thread.send.assert_not_awaited()
    assert "<#9>" in result.text
