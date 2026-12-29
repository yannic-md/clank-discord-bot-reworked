import asyncio
import logging
from datetime import date, datetime, timedelta
from logging import Logger

from discord.ext import tasks
from discord.ext.commands import AutoShardedBot, Cog

from core.db.repositories.global_chat.experience_repository import delete_days_before
from core.db.repositories.global_chat.message_repository import delete_messages_older_than
from features.global_chat.common.ids import utc_now
from features.global_chat.config import (
    RETENTION_BATCH_PAUSE_SECONDS,
    RETENTION_BATCH_SIZE,
    RETENTION_DAYS,
    RETENTION_INTERVAL_MINUTES,
    XP_DAY_RETENTION_DAYS,
)

logger: Logger = logging.getLogger("discord")


async def purge_expired_messages(now: datetime | None = None) -> int:
    """Delete the messages (and their copies) that are older than `RETENTION_DAYS`; returns how many were deleted.

    Done in batches with a pause in between: a big clean-up never blocks the table (or the event loop) for long.
    """
    cutoff: datetime = (now or utc_now()) - timedelta(days=RETENTION_DAYS)
    total: int = 0

    while True:
        deleted: int = await delete_messages_older_than(cutoff, RETENTION_BATCH_SIZE)
        total += deleted
        if deleted < RETENTION_BATCH_SIZE:
            return total
        await asyncio.sleep(RETENTION_BATCH_PAUSE_SECONDS)


async def purge_old_days(now: datetime | None = None) -> None:
    """Delete the numbers of single days that are older than `XP_DAY_RETENTION_DAYS`, batch after batch."""
    cutoff: date = ((now or utc_now()) - timedelta(days=XP_DAY_RETENTION_DAYS)).date()
    while await delete_days_before(cutoff, RETENTION_BATCH_SIZE) >= RETENTION_BATCH_SIZE:
        await asyncio.sleep(RETENTION_BATCH_PAUSE_SECONDS)


class GlobalChatRetention(Cog):
    """Cog with the job that removes Global-Chat messages after `RETENTION_DAYS` (and the numbers of single days after
    `XP_DAY_RETENTION_DAYS`)."""

    def __init__(self, client: AutoShardedBot) -> None:
        """Store the bot client."""
        self.client = client

    async def cog_load(self) -> None:
        """Start the job."""
        self.purge.start()

    async def cog_unload(self) -> None:
        """Stop the job."""
        self.purge.cancel()

    @tasks.loop(minutes=RETENTION_INTERVAL_MINUTES)
    async def purge(self) -> None:
        """Remove the expired messages. A failed run is logged and tried again at the next one."""
        # noinspection PyBroadException
        try:
            deleted: int = await purge_expired_messages()
            await purge_old_days()
        except Exception:
            logger.exception("Global-Chat retention job failed")
            return

        if deleted:
            logger.info("Global-Chat retention: removed %d expired messages", deleted)

    @purge.before_loop
    async def before_purge(self) -> None:
        """Wait until the bot is connected."""
        await self.client.wait_until_ready()


async def setup(client: AutoShardedBot) -> None:
    """Register the `GlobalChatRetention` cog."""
    await client.add_cog(GlobalChatRetention(client))
