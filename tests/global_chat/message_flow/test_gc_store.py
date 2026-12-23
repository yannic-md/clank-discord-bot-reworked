import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest

from core.db.repositories.global_chat.message_repository import DeliveryRecord, MessageRecord
from core.enums.global_chat import DeliveryStatus, MessageStatus, MessageType
from features.global_chat.config import PLAIN_GROUP_SECONDS
from features.global_chat.message_flow import store as store_module
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus
from features.global_chat.message_flow.store import MessageStore, continues
from tests.global_chat.queue_support import last_await
from tests.shared_support import reread

NOW = datetime(2026, 12, 7, 12, 0, 0)


def _message(message_id: int = 1) -> MessageRecord:
    return MessageRecord(message_id, MessageType.USER, 5, 1, 2, 3, "hi", None, None, MessageStatus.PENDING, NOW)


def _delivery(message_id: int = 1, guild_id: int = 10, copy_id: int | None = 900) -> DeliveryRecord:
    return DeliveryRecord(message_id, guild_id, 20, copy_id, DeliveryStatus.SENT, NOW)


# noinspection PyUnresolvedReferences
async def test_rows_are_buffered_until_they_are_flushed_in_the_right_order(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    async def record(name: str, *args: object) -> None:
        calls.append((name, args[0]))

    monkeypatch.setattr(store_module, "store_messages", lambda rows: record("messages", rows))
    monkeypatch.setattr(store_module, "store_deliveries", lambda rows: record("deliveries", rows))
    monkeypatch.setattr(store_module, "set_messages_status", lambda ids, status: record("status", ids))
    monkeypatch.setattr(store_module, "add_to_counter", AsyncMock())
    store = MessageStore()

    store.add_delivery(_delivery())
    store.add_message(_message())
    store.mark_distributed(1)
    assert store.buffered == 3

    await store.flush()

    assert calls == [
        ("messages", [_message()]),
        ("deliveries", [_delivery()]),
        ("status", [1]),
    ]  # a copy follows its message
    assert reread(store).buffered == 0


# noinspection PyUnresolvedReferences
async def test_flushing_an_empty_buffer_does_not_touch_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    monkeypatch.setattr(store_module, "store_messages", writer)

    await MessageStore().flush()

    writer.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_failed_write_keeps_the_rows_for_the_next_try_in_front_of_the_new_ones(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(store_module, "store_messages", AsyncMock(side_effect=ConnectionError("down")))
    monkeypatch.setattr(store_module, "store_deliveries", AsyncMock())
    monkeypatch.setattr(store_module, "set_messages_status", AsyncMock())
    monkeypatch.setattr(store_module, "add_to_counter", AsyncMock())
    store = MessageStore()
    store.add_message(_message(1))
    store.add_delivery(_delivery(1))
    store.mark_distributed(1)

    with caplog.at_level(logging.ERROR, logger="discord"):
        await store.flush()
    assert "could not write" in caplog.text
    assert store.buffered == 3

    store.add_message(_message(2))
    monkeypatch.setattr(store_module, "store_messages", writer := AsyncMock())
    await store.flush()

    assert [message.id for message in last_await(writer).args[0]] == [1, 2]
    assert reread(store).buffered == 0


def _database_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Writers that do nothing and lookups that find nothing."""
    for name in ("store_messages", "store_deliveries", "set_messages_status", "add_to_counter"):
        monkeypatch.setattr(store_module, name, AsyncMock())
    for name, nothing in (("get_message", None), ("previous_message", None), ("get_deliveries", []), ("get_copy_ids", {})):
        monkeypatch.setattr(store_module, name, AsyncMock(return_value=nothing))


# noinspection PyUnresolvedReferences
async def test_rows_are_found_while_they_are_being_written(monkeypatch: pytest.MonkeyPatch) -> None:
    _database_without_the_rows(monkeypatch)
    writing, release = asyncio.Event(), asyncio.Event()

    async def slow(_rows: object) -> None:
        writing.set()
        await release.wait()

    monkeypatch.setattr(store_module, "store_messages", slow)
    store = MessageStore()
    store.add_message(_message(1))
    store.add_delivery(_delivery(1))
    store.mark_distributed(1)
    flush = asyncio.create_task(store.flush())
    await writing.wait()

    found = await store.message(1)
    assert found is not None and found.status is MessageStatus.DISTRIBUTED
    assert (await store.message_by_copy(10, 900)).status is LookupStatus.FOUND
    assert await store.deliveries_of(1) == [_delivery(1)]
    assert await store.webhook_message_id(1, 10) == 900
    assert await store.message_before(2) == _message(1)

    store.add_message(_message(2))  # comes in while the others are written: it waits for the next time
    release.set()
    await flush

    assert store._messages == [_message(2)] and store.buffered == 1


# noinspection PyUnresolvedReferences
async def test_a_write_that_is_cancelled_keeps_its_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "store_messages", AsyncMock(side_effect=asyncio.CancelledError))
    store = MessageStore()
    store.add_message(_message(1))

    with pytest.raises(asyncio.CancelledError):
        await store.flush()

    assert store.buffered == 1  # `stop` writes them


# noinspection PyUnresolvedReferences
async def test_a_copy_whose_write_ends_while_the_database_is_asked_is_not_missed(monkeypatch: pytest.MonkeyPatch) -> None:
    _database_without_the_rows(monkeypatch)
    store = MessageStore()

    async def asked_before_the_write(nothing: Any) -> Any:
        await store.flush()  # the write ends after the query ran and before its answer is here
        return nothing

    monkeypatch.setattr(store_module, "get_deliveries", lambda *_: asked_before_the_write([]))
    monkeypatch.setattr(store_module, "get_copy_ids", lambda *_: asked_before_the_write({}))

    store.add_delivery(_delivery(1))
    assert await store.deliveries_of(1) == [_delivery(1)]
    store.add_delivery(_delivery(1))
    assert await store.copy_ids(10, [1]) == {1: 900}
    assert reread(store).buffered == 0


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(("stored", "status"), [(_message(1), LookupStatus.FOUND), (None, LookupStatus.UNKNOWN)])
async def test_a_copy_that_waits_for_its_write_is_found_although_its_message_is_written(
    monkeypatch: pytest.MonkeyPatch, stored: MessageRecord | None, status: LookupStatus
) -> None:
    monkeypatch.setattr(store_module, "resolve_copy", AsyncMock(return_value=CopyLookup(LookupStatus.UNKNOWN)))
    monkeypatch.setattr(store_module, "get_message", AsyncMock(return_value=stored))
    store = MessageStore()
    store.add_delivery(_delivery(1, guild_id=10, copy_id=900))

    result = await store.message_by_copy(10, 900)

    assert (result.status, result.message) == (status, stored)


# noinspection PyUnresolvedReferences
async def test_a_long_outage_cannot_grow_the_buffer_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "STORE_MAX_BUFFERED_ROWS", 2)
    monkeypatch.setattr(store_module, "store_messages", AsyncMock(side_effect=ConnectionError("down")))
    store = MessageStore()
    for message_id in (1, 2, 3):
        store.add_message(_message(message_id))
    store.add_delivery(_delivery(1))

    await store.flush()
    store.add_message(_message(4))
    await store.flush()

    assert [message.id for message in store._messages] == [3, 4]  # the oldest were dropped
    assert len(store._deliveries) == 1


# noinspection PyUnresolvedReferences
async def test_a_copy_that_is_not_written_yet_is_found_in_the_buffer(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = AsyncMock()
    monkeypatch.setattr(store_module, "resolve_copy", lookup)
    store = MessageStore()
    store.add_message(_message(1))
    store.add_delivery(_delivery(1, guild_id=10, copy_id=900))

    result = await store.message_by_copy(10, 900)

    assert (result.status, result.message) == (LookupStatus.FOUND, _message(1))
    lookup.assert_not_awaited()  # no query was needed


# noinspection PyUnresolvedReferences
async def test_a_copy_that_is_written_already_is_looked_up_in_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = AsyncMock(return_value=CopyLookup(LookupStatus.TOO_OLD))
    monkeypatch.setattr(store_module, "resolve_copy", lookup)
    store = MessageStore()
    store.add_delivery(_delivery(1, guild_id=10, copy_id=900))  # its message was flushed already: it is not in the buffer

    assert (await store.message_by_copy(10, 900)).status is LookupStatus.TOO_OLD
    assert (await store.message_by_copy(11, 901)).status is LookupStatus.TOO_OLD

    assert [call.args for call in lookup.await_args_list] == [(10, 900), (11, 901)]


# noinspection PyUnresolvedReferences
async def test_the_copies_of_several_messages_on_a_server_come_from_the_database_and_the_buffer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = AsyncMock(return_value={1: 900, 2: 901})
    monkeypatch.setattr(store_module, "get_copy_ids", stored)
    store = MessageStore()
    store.add_delivery(_delivery(2, guild_id=10, copy_id=911))  # not written yet - and newer than what the database says
    store.add_delivery(_delivery(3, guild_id=10, copy_id=912))
    store.add_delivery(_delivery(3, guild_id=11, copy_id=913))  # another server
    store.add_delivery(_delivery(4, guild_id=10, copy_id=None))  # never made
    store.add_delivery(_delivery(5, guild_id=10, copy_id=915))  # nobody asked for it

    assert await store.copy_ids(10, [1, 2, 3, 4]) == {1: 900, 2: 911, 3: 912}
    stored.assert_awaited_once_with(10, [1, 2, 3, 4])


# noinspection PyUnresolvedReferences
async def test_the_copy_of_a_message_is_found_in_the_buffer_then_in_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = AsyncMock(return_value=[_delivery(1, 30, 333), _delivery(1, 31, None)])
    monkeypatch.setattr(store_module, "get_deliveries", stored)
    store = MessageStore()
    store.add_delivery(_delivery(1, guild_id=10, copy_id=900))

    assert await store.webhook_message_id(1, 10) == 900
    stored.assert_not_awaited()
    assert await store.webhook_message_id(1, 30) == 333
    assert await store.webhook_message_id(1, 31) is None  # a copy that was never made
    assert await store.webhook_message_id(1, 32) is None


# noinspection PyUnresolvedReferences
async def test_the_writer_flushes_every_interval_and_once_more_when_it_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    monkeypatch.setattr(store_module, "store_messages", writer)
    monkeypatch.setattr(store_module, "store_deliveries", AsyncMock())
    monkeypatch.setattr(store_module, "set_messages_status", AsyncMock())
    monkeypatch.setattr(store_module, "STORE_FLUSH_INTERVAL_SECONDS", 0.01)
    store = MessageStore()

    store.start()
    store.start()  # starting twice changes nothing
    store.add_message(_message(1))
    await asyncio.sleep(0.05)
    assert writer.await_count == 1

    store.add_message(_message(2))
    await store.stop()

    assert reread(writer).await_count == 2
    assert store._task is None
    await store.stop()  # stopping a stopped store is fine


#
#                                       WHO WROTE ABOVE
#


def _said(message_id: int = 2, **changes: Any) -> MessageRecord:
    return replace(_message(message_id), **changes)


@pytest.mark.parametrize(
    ("previous", "expected"),
    [
        (_said(1), True),
        (_said(1, created_at=NOW - timedelta(seconds=PLAIN_GROUP_SECONDS)), True),
        (_said(1, created_at=NOW - timedelta(seconds=PLAIN_GROUP_SECONDS + 1)), False),
        (_said(1, author_id=6), False),
        (_said(1, origin_guild_id=2), False),
        (_said(1, type=MessageType.SERVER_JOIN), False),
        (None, False),
    ],
    ids=["the same", "a while ago", "too long ago", "somebody else", "another server", "an announcement", "none"],
)
def test_a_message_goes_on_after_one_of_the_same_author_and_server(previous: MessageRecord | None, expected: bool) -> None:
    assert continues(previous, _said()) is expected


def test_an_announcement_never_goes_on_after_anything() -> None:
    assert not continues(_said(1), _said(type=MessageType.SERVER_JOIN))


def test_the_newest_message_is_the_last_one_added_that_was_not_deleted() -> None:
    store = MessageStore()
    assert store.latest is None

    store.add_message(_said(1))
    store.add_message(_said(2))
    assert reread(store).latest == _said(2)

    store.forget(2)
    assert reread(store).latest == _said(1)
    store.forget(1)
    assert reread(store).latest is None


# noinspection PyUnresolvedReferences
async def test_the_message_before_one_comes_from_the_buffer_or_else_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "previous_message", database := AsyncMock(return_value=_said(1)))
    store = MessageStore()
    store.add_message(_said(5))
    store.add_message(_said(7))

    assert await store.message_before(7) == _said(5)
    database.assert_not_awaited()
    assert await store.message_before(5) == _said(1)
    database.assert_awaited_once_with(5)
