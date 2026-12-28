import logging
from logging import Logger

from discord import Guild, Member, RawThreadDeleteEvent, RawThreadUpdateEvent, Webhook
from discord.abc import GuildChannel
from discord.ext.commands import AutoShardedBot, Cog

from core.enums.language import SupportedLanguage
from features.global_chat.common.channels import is_webhook_channel
from features.global_chat.common.registry import GuildConfig
from features.global_chat.runtime import GlobalChatRuntime, init_runtime
from features.global_chat.setup.health import mark_broken

logger: Logger = logging.getLogger("discord")


class GlobalChatLifecycle(Cog):
    """Cog that keeps the Global-Chat running: it starts it when the bot is ready, keeps the statistics up to date and
    notices when the channel or the webhook of a server is gone (so nothing is sent into the void)."""

    def __init__(self, client: AutoShardedBot) -> None:
        """Create the runtime of the Global-Chat (it starts when the bot is ready)."""
        self.client = client
        self.runtime: GlobalChatRuntime = init_runtime(client)

    async def cog_unload(self) -> None:
        """Stop the Global-Chat and write what is left."""
        await self.runtime.stop()

    @Cog.listener()
    async def on_ready(self) -> None:
        """Load the connected servers and start the delivery - once, even if the bot reconnects."""
        await self.runtime.start()

    #
    #                                       SELF-HEALING
    #

    @Cog.listener()
    async def on_guild_channel_delete(self, channel: GuildChannel) -> None:
        """The channel of a Global-Chat was deleted - or the channel a thread of a Global-Chat belongs to."""
        registry = self.runtime.registry
        config: GuildConfig | None = registry.for_channel(channel.id) or registry.for_parent(channel.id)
        if config is not None:
            await mark_broken(self.runtime, config.guild_id, "channel_deleted")

    @Cog.listener()
    async def on_guild_remove(self, guild: Guild) -> None:
        """The bot was removed from a server (or the server was deleted)."""
        if self.runtime.registry.get(guild.id) is not None:
            await mark_broken(self.runtime, guild.id, "bot_removed")

    @Cog.listener()
    async def on_webhooks_update(self, channel: GuildChannel) -> None:
        """A webhook of a channel changed: if the Global-Chat runs there (or in a thread of it), check its webhook."""
        registry = self.runtime.registry
        config: GuildConfig | None = registry.for_channel(channel.id) or registry.for_parent(channel.id)
        if config is None or not is_webhook_channel(channel):
            return

        # noinspection PyBroadException
        try:
            webhooks: list[Webhook] = await channel.webhooks()
        except Exception:  # no permission to look, or Discord is not answering: the next failed delivery tells
            return

        # While Discord answered, the chat may have been set up again (connecting another channel deletes the
        # webhook here, and that is what this event is about): the list is about the old webhook then, and the server
        # must not be broken for it - the chat runs with a new webhook, somewhere else or in this channel.
        current: GuildConfig | None = registry.for_channel(channel.id) or registry.for_parent(channel.id)
        if current is None or current.webhook_id != config.webhook_id:
            return

        if all(webhook.id != config.webhook_id for webhook in webhooks):
            await mark_broken(self.runtime, config.guild_id, "webhook_deleted")

    @Cog.listener()
    async def on_raw_thread_update(self, payload: RawThreadUpdateEvent) -> None:
        """A thread changed (archived, locked, unlocked): the Global-Chat that runs in it takes note."""
        self.runtime.threads.on_thread_update(payload.thread_id, payload.data)

    @Cog.listener()
    async def on_raw_thread_delete(self, payload: RawThreadDeleteEvent) -> None:
        """A thread was deleted: if a Global-Chat ran in it, it is broken now."""
        config: GuildConfig | None = self.runtime.registry.for_channel(payload.thread_id)
        if config is not None and config.thread_id is not None:
            await mark_broken(self.runtime, config.guild_id, "thread_deleted")

    #
    #                                       LANGUAGE AND STATISTICS
    #

    @Cog.listener()
    async def on_guild_language_changed(self, guild_id: int, language: SupportedLanguage) -> None:
        """A server changed its language (`/server-language set`): the Global-Chat texts follow."""
        self.runtime.registry.set_language(guild_id, language)

    @Cog.listener()
    async def on_member_join(self, member: Member) -> None:
        """Somebody joined a server: its member count (and bot count) changed."""
        self.runtime.stats.member_joined(member)

    @Cog.listener()
    async def on_member_remove(self, member: Member) -> None:
        """Somebody left a server."""
        self.runtime.stats.member_left(member)

    @Cog.listener()
    async def on_guild_update(self, _before: Guild, after: Guild) -> None:
        """A server changed (its name, icon or description): its statistics are counted again."""
        if self.runtime.stats.tracks(after.id):
            self.runtime.stats.refresh(after)
            await self.runtime.stats.load_description(after.id)


async def setup(client: AutoShardedBot) -> None:
    """Register the `GlobalChatLifecycle` cog."""
    await client.add_cog(GlobalChatLifecycle(client))
