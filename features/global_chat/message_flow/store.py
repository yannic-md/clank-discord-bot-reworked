import asyncio
import logging
from collections.abc import Sequence
from dataclasses import replace
from logging import Logger

from core.db.repositories.global_chat.counter_repository import MESSAGES_TOTAL, add_to_counter
from core.db.repositories.global_chat.message_repository import (
    DeliveryRecord,
    MessageRecord,
    get_copy_ids,
    get_deliveries,
    get_message,
    set_messages_status,
    store_deliveries,
    store_messages,
)
from core.enums.global_chat import MessageStatus
from features.global_chat.config import STORE_FLUSH_INTERVAL_SECONDS, STORE_MAX_BUFFERED_ROWS
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus, resolve_copy

logger: Logger = logging.getLogger("discord")


class MessageStore:
    """Writes the messages and their copies to the database *behind* the message path: nothing waits for a database.

    New rows wait in memory for at most `STORE_FLUSH_INTERVAL_SECONDS` and are written in batches (messages first, then
    their copies, which refer to them). What is not written yet is still found by the lookups, so a reply or an edit to
    a message that was just sent works. The original message of a user is only deleted after it was passed on, so a crash
    before a flush loses nothing the user cannot send again.
    """

    def __init__(self) -> None:
        """Start with an empty buffer (see `start`)."""
        self._messages: list[MessageRecord] = []
        self._deliveries: list[DeliveryRecord] = []
        self._distributed: list[int] = []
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
            messages, self._messages = self._messages, []
            deliveries, self._deliveries = self._deliveries, []
            distributed, self._distributed = self._distributed, []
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
                # the rows go back in front of what came in meanwhile; the cap keeps a long outage from eating the memory
                self._messages = (messages + self._messages)[-STORE_MAX_BUFFERED_ROWS:]
                self._deliveries = (deliveries + self._deliveries)[-STORE_MAX_BUFFERED_ROWS:]
                self._distributed = (distributed + self._distributed)[-STORE_MAX_BUFFERED_ROWS:]

    #
    #                                       LOOKUPS
    #

    async def message_by_copy(self, guild_id: int, webhook_message_id: int) -> CopyLookup:
        """The Global-Chat message behind a copy: a message that is not written yet is found in the buffer, every other in
        the database (see `resolve_copy`, which also tells a copy that is too old)."""
        for delivery in reversed(self._deliveries):
            if delivery.guild_id == guild_id and delivery.webhook_message_id == webhook_message_id:
                message: MessageRecord | None = next(
                    (m for m in reversed(self._messages) if m.id == delivery.message_id), None
                )
                if message is not None:
                    return CopyLookup(LookupStatus.FOUND, message)
        return await resolve_copy(guild_id, webhook_message_id)

    async def message(self, message_id: int) -> MessageRecord | None:
        """A message by its ID: from the buffer if it was not written yet (as it is by now), otherwise from the database."""
        for buffered in reversed(self._messages):
            if buffered.id == message_id:
                done: bool = message_id in self._distributed
                return replace(buffered, status=MessageStatus.DISTRIBUTED) if done else buffered
        return await get_message(message_id)

    async def deliveries_of(self, message_id: int) -> list[DeliveryRecord]:
        """All the copies of a message that are known: the written ones and the ones that wait to be written."""
        merged: dict[int, DeliveryRecord] = {delivery.guild_id: delivery for delivery in await get_deliveries(message_id)}
        merged.update({delivery.guild_id: delivery for delivery in self._deliveries if delivery.message_id == message_id})
        return list(merged.values())

    async def copy_ids(self, guild_id: int, message_ids: Sequence[int]) -> dict[int, int]:
        """The Discord message IDs of the copies that some messages have on one server - the ones users copy there - with
        one query: the written ones from the database, the ones that wait to be written from the buffer."""
        found: dict[int, int] = await get_copy_ids(guild_id, message_ids)
        for delivery in self._deliveries:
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
