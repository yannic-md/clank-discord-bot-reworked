import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import discord
import pytest
from discord import Client, Forbidden, HTTPException, NotFound

from core.db.repositories.interactive_builder.interactive_item_repository import StoredMessage
from features.misc.builder.interactive import listeners
from features.misc.builder.interactive.listeners import InteractiveCleanup
from features.misc.builder.interactive.upkeep import cleanup
from features.misc.builder.interactive.upkeep.cleanup import (
    CLEANUP_TIME,
    CLEANUP_WEEKDAY,
    UNATTACHED_AFTER,
    SweepResult,
    is_cleanup_day,
    sweep,
    sweep_and_report,
)


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _not_found() -> NotFound:
    return NotFound(_response(404), "Unknown Message")


def _forbidden() -> Forbidden:
    return Forbidden(_response(403), "Missing Access")


def _in_trouble() -> HTTPException:
    return HTTPException(_response(503), "Service Unavailable")


def _channel(*, missing: tuple[int, ...] = (), reading: Exception | None = None) -> MagicMock:
    """A channel whose messages are there - except those `missing` - or that fails to be read with `reading`."""
    channel = MagicMock(spec=discord.TextChannel)

    async def fetch_message(message_id: int) -> MagicMock:
        if reading is not None:
            raise reading
        if message_id in missing:
            raise _not_found()
        return MagicMock(spec=discord.Message)

    channel.fetch_message = AsyncMock(side_effect=fetch_message)
    return channel


def _client(
    *guild_ids: int,
    unavailable: tuple[int, ...] = (),
    cached: dict[Any, Any] | None = None,
    fetched: dict[Any, Any] | None = None,
) -> MagicMock:
    """A bot that is in these servers, knows the `cached` channels and gets the `fetched` ones from Discord."""
    client = MagicMock(spec=Client)
    client.guilds = [SimpleNamespace(id=guild_id, unavailable=guild_id in unavailable) for guild_id in guild_ids]
    client.wait_until_ready = AsyncMock()
    client.is_closed = MagicMock(return_value=False)
    client.get_channel = MagicMock(side_effect=lambda channel_id: (cached or {}).get(channel_id))

    async def fetch_channel(channel_id: int) -> MagicMock:
        found = (fetched or {}).get(channel_id)
        if isinstance(found, Exception):
            raise found
        if found is None:
            raise _not_found()
        return found

    client.fetch_channel = AsyncMock(side_effect=fetch_channel)
    return client


# noinspection PyUnresolvedReferences
@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database: no servers and no messages stored, and every delete recorded."""
    database = SimpleNamespace(
        guild_ids=AsyncMock(return_value=[]),
        messages=AsyncMock(return_value=[]),
        delete_guild=AsyncMock(),
        delete_channel=AsyncMock(),
        delete_messages=AsyncMock(),
        delete_unattached=AsyncMock(return_value=0),
    )
    monkeypatch.setattr(cleanup, "list_stored_guild_ids", database.guild_ids)
    monkeypatch.setattr(cleanup, "list_stored_messages", database.messages)
    monkeypatch.setattr(cleanup, "delete_items_for_guild", database.delete_guild)
    monkeypatch.setattr(cleanup, "delete_items_for_channel", database.delete_channel)
    monkeypatch.setattr(cleanup, "delete_items_for_messages", database.delete_messages)
    monkeypatch.setattr(cleanup, "delete_unattached_items", database.delete_unattached)
    monkeypatch.setattr(cleanup, "PAUSE_BETWEEN_REQUESTS", 0)
    return database


def _messages(*entries: tuple[int, int, int]) -> list[StoredMessage]:
    """Stored messages as (guild, channel, message)."""
    return [StoredMessage(*entry) for entry in entries]


def _nothing_dropped(stored: SimpleNamespace) -> None:
    stored.delete_guild.assert_not_awaited()
    stored.delete_channel.assert_not_awaited()
    stored.delete_messages.assert_not_awaited()


# ------------------------------------------------------------------ servers


async def test_the_items_of_a_server_the_bot_is_not_in_any_more_are_dropped(stored: SimpleNamespace) -> None:
    stored.guild_ids.return_value = [1, 999]

    result = await sweep(_client(1))

    stored.delete_guild.assert_awaited_once_with(999)
    assert result.guilds == 1


async def test_a_bot_that_knows_no_server_at_all_does_not_take_that_for_the_truth(stored: SimpleNamespace) -> None:
    stored.guild_ids.return_value = [1, 999]

    result = await sweep(_client())

    stored.delete_guild.assert_not_awaited()
    assert result.guilds == 0


async def test_a_server_that_is_down_is_not_judged(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100))
    client = _client(1, unavailable=(1,), fetched={10: _channel(reading=_forbidden())})

    result = await sweep(client)

    _nothing_dropped(stored)
    client.fetch_channel.assert_not_awaited()
    assert result.channels == 0


# ------------------------------------------------------------------ messages


async def test_a_message_that_is_gone_loses_its_items_and_the_others_keep_theirs(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101), (1, 10, 102))
    channel = _channel(missing=(101,))

    result = await sweep(_client(1, cached={10: channel}))

    stored.delete_messages.assert_awaited_once_with([101])
    stored.delete_channel.assert_not_awaited()
    assert result.messages == 1 and channel.fetch_message.await_count == 3


async def test_a_channel_the_bot_may_not_read_any_more_loses_all_its_items(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101), (1, 10, 102))
    channel = _channel(reading=_forbidden())

    result = await sweep(_client(1, cached={10: channel}))

    stored.delete_channel.assert_awaited_once_with(10)
    stored.delete_messages.assert_not_awaited()
    assert result.channels == 1
    assert channel.fetch_message.await_count == 1  # what the first message says is true of the others


async def test_what_was_found_gone_before_the_channel_became_unreadable_is_dropped_with_the_channel(
    stored: SimpleNamespace,
) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101))
    channel = MagicMock(spec=discord.TextChannel)
    channel.fetch_message = AsyncMock(side_effect=[_not_found(), _forbidden()])

    result = await sweep(_client(1, cached={10: channel}))

    stored.delete_channel.assert_awaited_once_with(10)
    stored.delete_messages.assert_not_awaited()  # all of the channel's items go anyway
    assert result.channels == 1 and result.messages == 0


@pytest.mark.parametrize("error", [_not_found(), _forbidden()], ids=["gone", "no access"])
async def test_a_channel_that_is_gone_or_not_visible_any_more_loses_all_its_items(
    stored: SimpleNamespace, error: Exception
) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101))
    client = _client(1, fetched={10: error})

    result = await sweep(client)

    stored.delete_channel.assert_awaited_once_with(10)
    stored.delete_messages.assert_not_awaited()
    assert result.channels == 1


async def test_a_thread_the_bot_has_not_cached_is_asked_for_and_found(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100))
    thread = _channel()

    result = await sweep(_client(1, fetched={10: thread}))

    _nothing_dropped(stored)
    assert result.unchecked == 0 and thread.fetch_message.await_count == 1


async def test_a_channel_the_bot_has_cached_needs_no_request_for_the_channel(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100))
    client = _client(1, cached={10: _channel()})

    await sweep(client)

    client.fetch_channel.assert_not_awaited()


async def test_every_channel_is_judged_on_its_own(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 20, 200), (1, 20, 201))
    client = _client(1, cached={10: _channel(), 20: _channel(missing=(201,))})

    result = await sweep(client)

    stored.delete_messages.assert_awaited_once_with([201])
    stored.delete_channel.assert_not_awaited()
    assert result.messages == 1


# ------------------------------------------------------------------ what is left alone


@pytest.mark.parametrize(
    "client_for",
    [
        lambda: _client(1, fetched={10: _in_trouble()}),
        lambda: _client(1, cached={10: _channel(reading=_in_trouble())}),
        lambda: _client(1, cached={10: MagicMock(spec=discord.CategoryChannel)}),
    ],
    ids=["channel cannot be asked for", "message cannot be asked for", "no place for messages"],
)
async def test_what_cannot_be_found_out_is_left_alone(stored: SimpleNamespace, client_for: Callable[[], MagicMock]) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101))

    result = await sweep(client_for())

    _nothing_dropped(stored)
    assert result.unchecked == 2 and result.messages == 0 and result.channels == 0


async def test_a_message_in_trouble_does_not_hold_back_the_next_one(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100), (1, 10, 101))
    channel = MagicMock(spec=discord.TextChannel)
    channel.fetch_message = AsyncMock(side_effect=[_in_trouble(), _not_found()])

    result = await sweep(_client(1, cached={10: channel}))

    stored.delete_messages.assert_awaited_once_with([101])
    assert result.unchecked == 1 and result.messages == 1


async def test_a_bot_that_is_shutting_down_checks_nothing_more(stored: SimpleNamespace) -> None:
    stored.messages.return_value = _messages((1, 10, 100))
    client = _client(1, cached={10: _channel(missing=(100,))})
    client.is_closed.return_value = True

    await sweep(client)

    _nothing_dropped(stored)


# ------------------------------------------------------------------ items that never got a message


async def test_items_that_never_got_a_message_are_dropped_after_a_day(stored: SimpleNamespace) -> None:
    stored.delete_unattached.return_value = 3

    result = await sweep(_client(1))

    stored.delete_unattached.assert_awaited_once_with(UNATTACHED_AFTER)
    assert result.unattached == 3
    assert timedelta(days=1) == UNATTACHED_AFTER  # a message is sent within minutes, so a day is far from sending one


async def test_the_cleanup_waits_until_the_bot_knows_its_servers(stored: SimpleNamespace) -> None:
    client = _client(1)

    await sweep(client)

    client.wait_until_ready.assert_awaited_once()


async def test_the_log_says_what_the_cleanup_did(stored: SimpleNamespace, caplog: pytest.LogCaptureFixture) -> None:
    stored.guild_ids.return_value = [1, 999]
    stored.messages.return_value = _messages((1, 10, 100))
    stored.delete_unattached.return_value = 2
    client = _client(1, cached={10: _channel(missing=(100,))})

    with caplog.at_level(logging.INFO, logger="discord"):
        await sweep_and_report(client)

    assert "1 servers left, 0 channels gone or unreadable, 1 messages gone, 2 items without a message" in caplog.text


def test_a_cleanup_that_did_nothing_has_a_result_of_zeros() -> None:
    result = SweepResult()

    assert (result.guilds, result.channels, result.messages, result.unattached, result.unchecked) == (0, 0, 0, 0, 0)


# ------------------------------------------------------------------ the schedule


def test_the_cleanup_wakes_up_every_night_at_three_o_clock_in_berlin() -> None:
    assert InteractiveCleanup.weekly_cleanup.time == [CLEANUP_TIME]
    assert (CLEANUP_TIME.hour, CLEANUP_TIME.minute) == (3, 0)
    zone = CLEANUP_TIME.tzinfo
    assert isinstance(zone, ZoneInfo) and zone.key == "Europe/Berlin"
    assert time(3, 0, tzinfo=CLEANUP_TIME.tzinfo) == CLEANUP_TIME


def test_it_goes_through_everything_on_one_day_of_the_week_only() -> None:
    days = [datetime(2026, 11, 23 + offset, 3, 0, tzinfo=CLEANUP_TIME.tzinfo) for offset in range(7)]  # a Monday on

    assert [is_cleanup_day(day) for day in days].count(True) == 1
    assert is_cleanup_day(datetime(2026, 11, 29, 3, 0, tzinfo=CLEANUP_TIME.tzinfo))  # a Sunday
    assert CLEANUP_WEEKDAY == 6


async def test_loading_the_cog_starts_the_schedule_and_unloading_it_stops_it() -> None:
    client = _client(1)
    cog = InteractiveCleanup(client)

    await cog.cog_load()
    assert cog.weekly_cleanup.is_running()
    await cog.cog_unload()
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert not cog.weekly_cleanup.is_running()


async def test_on_the_day_of_the_week_the_cleanup_runs_with_the_bot(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(1)
    report = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "sweep_and_report", report)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "is_cleanup_day", lambda _now: True)
    cog = InteractiveCleanup(client)

    await cog.weekly_cleanup.coro(cog)

    report.assert_awaited_once_with(client)


async def test_on_every_other_night_nothing_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    report = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "sweep_and_report", report)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "is_cleanup_day", lambda _now: False)
    cog = InteractiveCleanup(_client(1))

    await cog.weekly_cleanup.coro(cog)

    report.assert_not_called()


async def test_a_run_that_fails_is_only_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "sweep_and_report", AsyncMock(side_effect=RuntimeError("database is away")))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "is_cleanup_day", lambda _now: True)
    cog = InteractiveCleanup(_client(1))

    with caplog.at_level(logging.ERROR, logger="discord"):
        await cog.weekly_cleanup.coro(cog)  # must not raise: the next week is still to come

    assert "Could not clean up interactive builder items." in caplog.text
