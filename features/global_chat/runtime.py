import asyncio
import logging
from collections.abc import Awaitable, Callable
from logging import Logger

from discord import Client, Guild

from core.db.repositories.global_chat.message_repository import DeliveryRecord
from core.enums.global_chat import DeliveryStatus, MessageDesign
from core.setup.dotenv import YOUTUBE_API_KEY
from features.global_chat.channel.topic import TopicService
from features.global_chat.channel.welcome import WelcomeService
from features.global_chat.common.ids import utc_now
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.stats import StatsService
from features.global_chat.config import (
    CLOSURE_CHECK_INTERVAL_SECONDS,
    STATS_REFRESH_INTERVAL_SECONDS,
    TOPIC_UPDATE_INTERVAL_SECONDS,
)
from features.global_chat.delivery.engine import DeliveryQueue
from features.global_chat.delivery.jobs import DeliveryAction, DeliveryJob, JobOutcome
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.delivery.sender import WebhookSender
from features.global_chat.delivery.threads import ThreadWatcher
from features.global_chat.levels.experience import ExperienceService
from features.global_chat.levels.icons import RankIcons
from features.global_chat.levels.ranks import rank_of
from features.global_chat.message_flow.mentions import MentionNotifier
from features.global_chat.message_flow.message_actions import MessageActions
from features.global_chat.message_flow.model import InviteCard, LinkCard
from features.global_chat.message_flow.pipeline import MessagePipeline
from features.global_chat.message_flow.rebuild import Rebuilder
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.previews.discord_embeds import raw_embeds_of
from features.global_chat.previews.invite_cards import InviteCards
from features.global_chat.previews.links import LinkPreviewer
from features.global_chat.previews.media import MediaCollector
from features.global_chat.previews.replies import ReplyResolver
from features.global_chat.previews.status_avatar import StatusAvatars
from features.global_chat.rules.rules import RulesBook
from features.global_chat.rules.verification import VerificationService
from features.global_chat.safety.guards import PRIORITY_CONTENT, PRIORITY_VERIFICATION
from features.global_chat.safety.link_safety import LinkSafety
from features.global_chat.setup.health import mark_broken
from features.global_chat.setup.setup_service import reopen_due
from features.misc.builder.tasks import run_in_background

logger: Logger = logging.getLogger("discord")

SetupBlocker = Callable[[Guild], Awaitable[str | None]]
"""Decides whether a server may join the Global-Chat: the reason (a text) why not, or `None`. Later parts of the Global-Chat
(server bans, the word filter for server names) add theirs to `GlobalChatRuntime.setup_blockers`."""


class GlobalChatRuntime:
    """Everything the Global-Chat keeps alive while the bot runs: the connected servers, the statistics, the message store
    and the delivery queue. One of it exists per bot (see `init_runtime`); the commands and the message path reach it with
    `get_runtime`.
    """

    def __init__(self, client: Client) -> None:
        """Create the parts. Nothing runs and nothing is loaded before `start`."""
        self.client: Client = client
        self.registry: GuildRegistry = GuildRegistry()
        self.stats: StatsService = StatsService(client)
        self.store: MessageStore = MessageStore()
        self.preferences: UserPreferences = UserPreferences()
        self.experience: ExperienceService = ExperienceService()
        self.preferences.nickname_wait = lambda user_id: rank_of(self.experience.level_of(user_id)).nickname_wait
        self.rank_icons: RankIcons = RankIcons()
        self.threads: ThreadWatcher = ThreadWatcher(client, self.registry)
        self.queue: DeliveryQueue = DeliveryQueue(
            WebhookSender(client, self.registry, self.store, self.threads),
            on_result=self._store_result,
            on_target_gone=self._target_gone,
        )
        self.pipeline: MessagePipeline = MessagePipeline(
            client,
            self.registry,
            self.stats,
            self.store,
            self.queue,
            preferences=self.preferences,
            experience=self.experience,
        )
        self.rebuilder: Rebuilder = Rebuilder(
            client, self.registry, self.stats, preferences=self.preferences, experience=self.experience
        )
        self.actions: MessageActions = MessageActions(self.registry, self.store, self.queue, self.rebuilder)
        self.actions.taken_down_listeners.append(self.experience.revoke)
        self.replies: ReplyResolver = ReplyResolver(self.store, self.rebuilder)
        self.notifier: MentionNotifier = MentionNotifier(client, self.registry, self.store)
        self.safety: LinkSafety = LinkSafety()
        self.media: MediaCollector = MediaCollector()
        self.links: LinkPreviewer = LinkPreviewer(self.safety, youtube_key=YOUTUBE_API_KEY, raw_embeds=raw_embeds_of(client))
        self.invites: InviteCards = InviteCards(client)
        self.avatars: StatusAvatars = StatusAvatars(client, self.preferences)
        self.pipeline.steps.extend(
            [self.replies.step, self.media.step, self.links.step, self.invites.step, self.avatars.step]
        )
        self.pipeline.add_guard(PRIORITY_CONTENT + 10, self.safety.guard)
        self.actions.text_checks.append(self.safety.check_text)
        self.actions.card_builder = self._cards_for
        self.pipeline.mention_hook = self.notifier.schedule
        self.notifier.filters.append(lambda recipient, _: self.preferences.wants_mention_dm(recipient))
        self.rules: RulesBook = RulesBook()
        self.verification: VerificationService = VerificationService(self.pipeline.handle, self.rules)
        self.pipeline.add_guard(PRIORITY_VERIFICATION, self.verification.guard)
        self.topic: TopicService = TopicService(client, self.registry, self.stats)
        self.welcome: WelcomeService = WelcomeService(client, self.registry, self.stats, self.store, self.queue)
        self.setup_blockers: list[SetupBlocker] = []
        self.started: bool = False
        self._stats_task: asyncio.Task[None] | None = None
        self._description_task: asyncio.Task[None] | None = None
        self._topic_task: asyncio.Task[None] | None = None
        self._closure_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Load the connected servers and start the workers. Does nothing if it was done already (the bot may become
        ready more than once when it reconnects)."""
        if self.started:
            return
        self.started = True

        await self.registry.load()
        await self.threads.load()
        await self.rules.load()
        await self.verification.load()
        await self.preferences.load()
        await self.experience.load()
        await self.stats.refresh_many((config.guild_id for config in self.registry.all()), spread_seconds=0)
        self.store.start()
        self.experience.start()
        self.queue.start()
        self.notifier.start()
        self._stats_task = asyncio.create_task(self._refresh_stats())
        self._description_task = asyncio.create_task(self._load_descriptions())
        self._topic_task = asyncio.create_task(self._refresh_topics())
        self._closure_task = asyncio.create_task(self._reopen_closed())

        # noinspection PyBroadException
        try:
            resumed: int = await self.pipeline.resume_pending()
        except Exception:
            logger.exception("Global-Chat could not resume the messages that were not finished")
        else:
            if resumed:
                logger.info("Global-Chat resumed %d messages that were not finished", resumed)

    async def stop(self) -> None:
        """Stop everything and write what is left."""
        self.started = False
        running = (self._stats_task, self._description_task, self._topic_task, self._closure_task)
        tasks = [task for task in running if task is not None]
        self._stats_task = self._description_task = self._topic_task = self._closure_task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

        await self.verification.close()
        await self.links.close()
        await self.notifier.stop()
        await self.queue.stop()
        await self.store.stop()
        await self.experience.stop()

    async def _refresh_stats(self) -> None:
        """Count the servers again and again, one round every `STATS_REFRESH_INTERVAL_SECONDS`."""
        while True:
            await asyncio.sleep(STATS_REFRESH_INTERVAL_SECONDS)
            # noinspection PyBroadException
            try:
                await self.stats.refresh_many(config.guild_id for config in self.registry.all())
            except Exception:
                logger.exception("Global-Chat could not refresh the server statistics")

    async def _load_descriptions(self) -> None:
        """Ask once for the descriptions of the community servers: the cached guilds may not have them."""
        # noinspection PyBroadException
        try:
            await self.stats.load_descriptions(config.guild_id for config in self.registry.all())
        except Exception:
            logger.exception("Global-Chat could not load the server descriptions")

    async def _cards_for(self, text: str, user_id: int) -> tuple[tuple[str, ...], tuple[LinkCard | InviteCard, ...]]:
        """The media and the cards for the links and invites of a text (for an edited message)."""
        media, links = await self.links.previews(text)
        invites = await self.invites.cards_for(text, user_id)
        return tuple(media), (*links, *invites)

    async def _refresh_topics(self) -> None:
        """Write the descriptions of the chat channels again and again, one round every `TOPIC_UPDATE_INTERVAL_SECONDS`."""
        while True:
            await asyncio.sleep(TOPIC_UPDATE_INTERVAL_SECONDS)
            # noinspection PyBroadException
            try:
                await self.topic.refresh_all()
            except Exception:
                logger.exception("Global-Chat could not refresh the channel descriptions")

    async def _reopen_closed(self) -> None:
        """Open the chats whose time has come, again and again - one look every `CLOSURE_CHECK_INTERVAL_SECONDS`."""
        while True:
            await asyncio.sleep(CLOSURE_CHECK_INTERVAL_SECONDS)
            # noinspection PyBroadException
            try:
                await reopen_due(self)
            except Exception:
                logger.exception("Global-Chat could not open the chats whose time has come")

    def _store_result(self, job: DeliveryJob, outcome: JobOutcome) -> None:
        """What became of a send: it is stored as the copy of the message on that server."""
        if job.action is not DeliveryAction.SEND:
            return

        config = self.registry.get(job.guild_id)
        payload: object = job.payload
        design: MessageDesign = MessageDesign.CLASSIC
        status_avatar: bool = False
        if isinstance(payload, OutgoingMessage) and payload.design is not None:
            design, status_avatar = payload.design, payload.status_avatar
        self.store.add_delivery(
            DeliveryRecord(
                message_id=job.message_id,
                guild_id=job.guild_id,
                channel_id=config.channel_id if config is not None else 0,
                webhook_message_id=outcome.webhook_message_id,
                status=outcome.status,
                sent_at=utc_now() if outcome.status is DeliveryStatus.SENT else None,
                design=design,
                status_avatar=status_avatar,
            )
        )

    def _target_gone(self, guild_id: int, reason: str) -> None:
        """The queue found a webhook that does not work any more: the server is marked as broken in the background."""
        run_in_background(self._mark_broken(guild_id, reason))

    async def _mark_broken(self, guild_id: int, reason: str) -> None:
        await mark_broken(self, guild_id, reason)

    def server_connected(self, guild: Guild) -> None:
        """A server was set up (or repaired): it is sent to again, and its statistics are counted."""
        self.queue.revive(guild.id)
        self.stats.refresh(guild)

    def server_disconnected(self, guild_id: int) -> None:
        """A server left the Global-Chat: nothing is sent to it, nothing is counted for it."""
        self.queue.forget(guild_id)
        self.stats.forget(guild_id)
        self.threads.forget(guild_id)


_runtime: GlobalChatRuntime | None = None


def init_runtime(client: Client) -> GlobalChatRuntime:
    """Create the runtime of the bot (replacing an older one)."""
    global _runtime
    runtime: GlobalChatRuntime = GlobalChatRuntime(client)
    _runtime = runtime
    return runtime


def get_runtime() -> GlobalChatRuntime:
    """The runtime of the bot.

    Raises:
        RuntimeError: The Global-Chat was not loaded (`init_runtime` was not called).
    """
    runtime: GlobalChatRuntime | None = _runtime
    if runtime is None:
        raise RuntimeError("The Global-Chat is not loaded.")
    return runtime
