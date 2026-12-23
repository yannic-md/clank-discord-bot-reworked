import asyncio
import logging
from collections import deque
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from logging import Logger

from core.db.repositories.global_chat.counter_repository import MESSAGES_TOTAL, add_to_counter
from core.db.repositories.global_chat.message_repository import (
    DeliveryRecord,
    MessageRecord,
    get_copy_ids,
    get_deliveries,
    get_message,
    previous_message,
    set_messages_status,
    store_deliveries,
    store_messages,
)
from core.enums.global_chat import MessageStatus, MessageType
from features.global_chat.config import (
    LATEST_MESSAGES_KEPT,
    PLAIN_GROUP_SECONDS,
    STORE_FLUSH_INTERVAL_SECONDS,
    STORE_MAX_BUFFERED_ROWS,
)
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus, resolve_copy

logger: Logger = logging.getLogger("discord")


def continues(previous: MessageRecord | None, record: MessageRecord) -> bool:
    """Whether `record` goes on where `previous` ended: a chat message of the same person from the same server, soon after.
    The webhook then has the same name and picture for both, and Discord shows them only above the first one."""
    return (
        previous is not None
        and previous.type is MessageType.USER
        and record.type is MessageType.USER
        and previous.author_id == record.author_id
        and previous.origin_guild_id == record.origin_guild_id
        and record.created_at - previous.created_at <= timedelta(seconds=PLAIN_GROUP_SECONDS)
    )


class MessageStore:
    """Writes the messages and their copies to the database *behind* the message path: nothing waits for a database.

    New rows wait in memory for at most `STORE_FLUSH_INTERVAL_SECONDS` and are written in batches (messages first, then
    their copies, which refer to them). A row stays in memory until the database has it, and the lookups look there first,
    so a reply or an edit to a message that was just sent works. The original message of a user is only deleted after it
    was passed on, so a crash before a flush loses nothing the user cannot send again.
    """

    def __init__(self) -> None:
        """Start with an empty buffer (see `start`)."""
        self._messages: list[MessageRecord] = []
        self._deliveries: list[DeliveryRecord] = []
        self._distributed: list[int] = []
        self._latest: deque[MessageRecord] = deque(maxlen=LATEST_MESSAGES_KEPT)
        self._task: asyncio.Task[None] | None = None
        self._flush_lock: asyncio.Lock = asyncio.Lock()

    #
    #                                       LIFECYCLE
    #

    def start(self) -> None:
        """Start writing the buffer to the database every `STORE_FLUSH_INTERVAL_SECONDS`."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Stop the writer and write what is left."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.flush()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(STORE_FLUSH_INTERVAL_SECONDS)
            await self.flush()

    #
    #                                       WRITING
    #

    def add_message(self, record: MessageRecord) -> None:
        """A new message (it is `pending` until all its copies are done)."""
        self._messages.append(record)
        self._latest.append(record)

    def forget(self, message_id: int) -> None:
        """A message was deleted: it does not stand above the next one any more."""
        self._latest = deque((record for record in self._latest if record.id != message_id), LATEST_MESSAGES_KEPT)

    def add_delivery(self, record: DeliveryRecord) -> None:
        """What became of the copy of a message on one server."""
        self._deliveries.append(record)

    def mark_distributed(self, message_id: int) -> None:
        """All the copies of a message are done."""
        self._distributed.append(message_id)

    @property
    def buffered(self) -> int:
        """How many rows wait to be written."""
        return len(self._messages) + len(self._deliveries) + len(self._distributed)

    async def flush(self) -> None:
        """Write everything that waits. A failure is logged and the rows stay for the next try (up to a cap)."""
        async with self._flush_lock:
            # copies: the rows stay in the buffer, where the lookups find them, until they are written
            messages, deliveries, distributed = list(self._messages), list(self._deliveries), list(self._distributed)
            if not (messages or deliveries or distributed):
                return

            # noinspection PyBroadException
            try:
                await store_messages(messages)
                await store_deliveries(deliveries)
                await set_messages_status(distributed, MessageStatus.DISTRIBUTED)
                if distributed:
                    await add_to_counter(MESSAGES_TOTAL, len(distributed))
            except Exception:
                logger.exception("Global-Chat could not write %d rows to the database, trying again", self.buffered)
                # the cap keeps a long outage from eating the memory: the oldest rows are dropped
                del self._messages[:-STORE_MAX_BUFFERED_ROWS]
                del self._deliveries[:-STORE_MAX_BUFFERED_ROWS]
                del self._distributed[:-STORE_MAX_BUFFERED_ROWS]
            else:  # (what came in while writing stands behind what was written)
                del self._messages[: len(messages)]
                del self._deliveries[: len(deliveries)]
                del self._distributed[: len(distributed)]

    #
    #                                       LOOKUPS
    #

    async def message_by_copy(self, guild_id: int, webhook_message_id: int) -> CopyLookup:
        """The Global-Chat message behind a copy: a message that is not written yet is found in the buffer, every other in
        the database (see `resolve_copy`, which also tells a copy that is too old)."""
        waiting: DeliveryRecord | None = next(
            (
                delivery
                for delivery in reversed(self._deliveries)
                if delivery.guild_id == guild_id and delivery.webhook_message_id == webhook_message_id
            ),
            None,
        )
        if waiting is not None:
            buffered = next((m for m in reversed(self._messages) if m.id == waiting.message_id), None)
            if buffered is not None:
                return CopyLookup(LookupStatus.FOUND, buffered)

        found: CopyLookup = await resolve_copy(guild_id, webhook_message_id)
        if found.status is LookupStatus.UNKNOWN and waiting is not None:  # its message is written, the copy not yet
            message: MessageRecord | None = await self.message(waiting.message_id)
            if message is not None:
                return CopyLookup(LookupStatus.FOUND, message)
        return found

    @property
    def latest(self) -> MessageRecord | None:
        """The newest message of the chat since the start that was not deleted, `None` if there is none."""
        return self._latest[-1] if self._latest else None

    async def message_before(self, message_id: int) -> MessageRecord | None:
        """The message of the chat right before another one, deleted ones left out: from the buffer if it waits there,
        otherwise from the database."""
        for buffered in reversed(self._messages):
            if buffered.id < message_id:
                return buffered
        return await previous_message(message_id)

    async def message(self, message_id: int) -> MessageRecord | None:
        """A message by its ID: from the buffer if it was not written yet (as it is by now), otherwise from the database."""
        for buffered in reversed(self._messages):
            if buffered.id == message_id:
                done: bool = message_id in self._distributed
                return replace(buffered, status=MessageStatus.DISTRIBUTED) if done else buffered
        return await get_message(message_id)

    async def deliveries_of(self, message_id: int) -> list[DeliveryRecord]:
        """All the copies of a message that are known: the written ones and the ones that wait to be written."""
        waiting: list[DeliveryRecord] = list(self._deliveries)  # (read first: a write that ends meanwhile hides nothing)
        merged: dict[int, DeliveryRecord] = {delivery.guild_id: delivery for delivery in await get_deliveries(message_id)}
        for delivery in (*waiting, *self._deliveries):
            if delivery.message_id == message_id:
                merged[delivery.guild_id] = delivery
        return list(merged.values())

    async def copy_ids(self, guild_id: int, message_ids: Sequence[int]) -> dict[int, int]:
        """The Discord message IDs of the copies that some messages have on one server - the ones users copy there - with
        one query: the written ones from the database, the ones that wait to be written from the buffer."""
        waiting: list[DeliveryRecord] = list(self._deliveries)  # (read first, as in `deliveries_of`)
        found: dict[int, int] = await get_copy_ids(guild_id, message_ids)
        for delivery in (*waiting, *self._deliveries):
            if (
                delivery.guild_id == guild_id
                and delivery.message_id in message_ids
                and delivery.webhook_message_id is not None
            ):
                found[delivery.message_id] = delivery.webhook_message_id
        return found

    async def webhook_message_id(self, message_id: int, guild_id: int) -> int | None:
        """The Discord message ID of the copy of a message on a server (`CopyResolver`): buffer first, then the database."""
        for delivery in reversed(self._deliveries):
            if delivery.message_id == message_id and delivery.guild_id == guild_id:
                return delivery.webhook_message_id

        for stored in await get_deliveries(message_id):
            if stored.guild_id == guild_id:
                return stored.webhook_message_id
        return None
