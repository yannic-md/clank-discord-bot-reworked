import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from discord.utils import time_snowflake

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus, MessageType
from features.global_chat.config import RETENTION_BATCH_SIZE, RETENTION_DAYS, XP_DAY_RETENTION_DAYS
from features.global_chat.entrypoints import retention
from features.global_chat.entrypoints.retention import GlobalChatRetention, purge_expired_messages, setup
from features.global_chat.message_flow import lookup
from features.global_chat.message_flow.lookup import JumpLink, LookupStatus, parse_jump_link, resolve_copy, resolve_jump_link

NOW = datetime(2026, 12, 7, 12, 0, 0)


def _snowflake(at: datetime) -> int:
    """A Discord message ID made at `at` (naive UTC)."""
    from datetime import UTC

    return time_snowflake(at.replace(tzinfo=UTC))


def _message() -> MessageRecord:
    return MessageRecord(10, MessageType.USER, 5, 1, 2, 3, "hi", None, None, MessageStatus.DISTRIBUTED, NOW)


#
#                                       LOOKUP
#


@pytest.mark.parametrize(
    "link",
    [
        "https://discord.com/channels/1/2/3",
        "  https://discordapp.com/channels/1/2/3 ",
        "https://ptb.discord.com/channels/1/2/3",
        "http://canary.discord.com/channels/1/2/3",
    ],
)
def test_a_jump_link_is_taken_apart(link: str) -> None:
    assert parse_jump_link(link) == JumpLink(1, 2, 3)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello",
        "https://discord.com/channels/@me/2/3",
        "https://example.com/channels/1/2/3",
        "see https://discord.com/channels/1/2/3",
    ],
)
def test_a_text_that_is_no_jump_link_is_not_taken_apart(text: str) -> None:
    assert parse_jump_link(text) is None


# noinspection PyUnresolvedReferences
async def test_a_copy_that_is_stored_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    finder = AsyncMock(return_value=_message())
    monkeypatch.setattr(lookup, "get_message_by_copy", finder)
    copy_id = _snowflake(NOW - timedelta(days=1))

    result = await resolve_copy(1, copy_id, now=NOW)

    assert (result.status, result.message) == (LookupStatus.FOUND, _message())
    finder.assert_awaited_once_with(1, copy_id)


# noinspection PyUnresolvedReferences
async def test_a_copy_that_is_not_stored_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookup, "get_message_by_copy", AsyncMock(return_value=None))

    result = await resolve_copy(1, _snowflake(NOW - timedelta(days=1)), now=NOW)

    assert (result.status, result.message) == (LookupStatus.UNKNOWN, None)


# noinspection PyUnresolvedReferences
async def test_a_copy_older_than_the_retention_is_too_old_without_asking_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finder = AsyncMock()
    monkeypatch.setattr(lookup, "get_message_by_copy", finder)

    result = await resolve_copy(1, _snowflake(NOW - timedelta(days=RETENTION_DAYS, minutes=1)), now=NOW)

    assert result.status is LookupStatus.TOO_OLD
    finder.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_copy_just_inside_the_retention_is_still_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    finder = AsyncMock(return_value=None)
    monkeypatch.setattr(lookup, "get_message_by_copy", finder)

    result = await resolve_copy(1, _snowflake(NOW - timedelta(days=RETENTION_DAYS, minutes=-1)), now=NOW)

    assert result.status is LookupStatus.UNKNOWN
    finder.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_the_time_now_is_the_default_for_the_age_of_a_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookup, "get_message_by_copy", AsyncMock(return_value=None))
    monkeypatch.setattr(lookup, "utc_now", lambda: NOW)

    assert (await resolve_copy(1, _snowflake(NOW - timedelta(days=100)))).status is LookupStatus.TOO_OLD


# noinspection PyUnresolvedReferences
async def test_a_jump_link_is_resolved_like_the_copy_it_points_to(monkeypatch: pytest.MonkeyPatch) -> None:
    finder = AsyncMock(return_value=_message())
    monkeypatch.setattr(lookup, "get_message_by_copy", finder)
    copy_id = _snowflake(NOW - timedelta(hours=1))

    result = await resolve_jump_link(f"https://discord.com/channels/7/8/{copy_id}", now=NOW)

    assert result.status is LookupStatus.FOUND
    finder.assert_awaited_once_with(7, copy_id)


async def test_a_text_that_is_no_jump_link_is_unknown() -> None:
    assert (await resolve_jump_link("nope")).status is LookupStatus.UNKNOWN


#
#                                       RETENTION
#


# noinspection PyUnresolvedReferences
async def test_the_clean_up_deletes_everything_older_than_the_retention(monkeypatch: pytest.MonkeyPatch) -> None:
    deleter = AsyncMock(return_value=3)
    monkeypatch.setattr(retention, "delete_messages_older_than", deleter)

    assert await purge_expired_messages(NOW) == 3

    deleter.assert_awaited_once_with(NOW - timedelta(days=RETENTION_DAYS), RETENTION_BATCH_SIZE)


# noinspection PyUnresolvedReferences
async def test_the_numbers_of_old_days_are_deleted_batch_after_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    deleter = AsyncMock(side_effect=[RETENTION_BATCH_SIZE, 0])
    pause = AsyncMock()
    monkeypatch.setattr(retention, "delete_days_before", deleter)
    monkeypatch.setattr(asyncio, "sleep", pause)

    await retention.purge_old_days(NOW)

    cutoff = (NOW - timedelta(days=XP_DAY_RETENTION_DAYS)).date()
    assert deleter.await_args_list == [call(cutoff, RETENTION_BATCH_SIZE)] * 2
    pause.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_a_big_clean_up_goes_on_batch_after_batch_with_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    deleter = AsyncMock(side_effect=[RETENTION_BATCH_SIZE, RETENTION_BATCH_SIZE, 5])
    pause = AsyncMock()
    monkeypatch.setattr(retention, "delete_messages_older_than", deleter)
    monkeypatch.setattr(asyncio, "sleep", pause)

    assert await purge_expired_messages(NOW) == 2 * RETENTION_BATCH_SIZE + 5

    assert deleter.await_count == 3
    assert pause.await_count == 2


# noinspection PyUnresolvedReferences
async def test_the_clean_up_works_with_the_current_time_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    deleter = AsyncMock(return_value=0)
    monkeypatch.setattr(retention, "delete_messages_older_than", deleter)
    monkeypatch.setattr(retention, "utc_now", lambda: NOW)

    await purge_expired_messages()

    assert deleter.await_args is not None
    assert deleter.await_args.args[0] == NOW - timedelta(days=RETENTION_DAYS)


async def test_the_job_removes_the_expired_messages_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(retention, "purge_expired_messages", AsyncMock(return_value=7))
    monkeypatch.setattr(retention, "purge_old_days", old_days := AsyncMock())
    cog = GlobalChatRetention(MagicMock())

    with caplog.at_level("INFO", logger="discord"):
        await GlobalChatRetention.purge.coro(cog)

    assert "removed 7 expired messages" in caplog.text
    old_days.assert_awaited_once_with()


async def test_the_job_stays_quiet_when_nothing_expired(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(retention, "purge_expired_messages", AsyncMock(return_value=0))
    monkeypatch.setattr(retention, "purge_old_days", AsyncMock())

    with caplog.at_level("INFO", logger="discord"):
        await GlobalChatRetention.purge.coro(GlobalChatRetention(MagicMock()))

    assert "retention" not in caplog.text


async def test_a_failed_run_of_the_job_is_logged_and_does_not_stop_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(retention, "purge_expired_messages", AsyncMock(side_effect=RuntimeError("database is gone")))

    with caplog.at_level("ERROR", logger="discord"):
        await GlobalChatRetention.purge.coro(GlobalChatRetention(MagicMock()))

    assert "retention job failed" in caplog.text


async def test_the_job_waits_for_the_bot_and_starts_and_stops_with_the_cog() -> None:
    client = MagicMock()
    client.wait_until_ready = AsyncMock()
    cog = GlobalChatRetention(client)
    purge = MagicMock()
    cog.purge = purge

    await GlobalChatRetention.before_purge(cog)
    await cog.cog_load()
    await cog.cog_unload()

    client.wait_until_ready.assert_awaited_once()
    purge.start.assert_called_once_with()
    purge.cancel.assert_called_once_with()


async def test_the_cog_is_registered() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await setup(client)

    assert isinstance(client.add_cog.await_args.args[0], GlobalChatRetention)
