import logging
from logging import Logger

from discord import Message
from discord.ext.commands import AutoShardedBot, Cog

from features.global_chat.runtime import get_runtime

logger: Logger = logging.getLogger("discord")


class GlobalChatMessages(Cog):
    """Cog that hands every message that is written to the pipeline of the Global-Chat."""

    def __init__(self, client: AutoShardedBot) -> None:
        """Store the bot client."""
        self.client = client

    @Cog.listener()
    async def on_message(self, message: Message) -> None:
        """Pass on the message if it was written in a Global-Chat channel. Whatever goes wrong stays with this message."""
        runtime = get_runtime()
        if not runtime.started:
            return

        # noinspection PyBroadException
        try:
            await runtime.pipeline.handle(message)
        except Exception:
            logger.exception("The Global-Chat could not handle message %s", message.id)


async def setup(client: AutoShardedBot) -> None:
    """Register the `GlobalChatMessages` cog."""
    await client.add_cog(GlobalChatMessages(client))
