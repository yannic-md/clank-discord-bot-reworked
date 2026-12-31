import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from logging import Logger
from typing import Any

from discord import Client, Forbidden, HTTPException, Member, Message, NotFound, StickerFormatType
from discord import MessageType as DiscordMessageType

from core.db.repositories.global_chat.message_repository import (
    MessageRecord,
    get_deliveries,
    pending_messages,
    set_messages_status,
)
from core.enums.global_chat import DeliveryStatus, MessageDesign, MessageStatus, MessageType, QueuePriority
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.channels import partial_message
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.ids import new_message_id, utc_now
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.sanitize import message_text, ping_only
from features.global_chat.common.server_profile import shown_invite, shown_server
from features.global_chat.common.stats import ServerStats, StatsService
from features.global_chat.config import (
    AUTHOR_AVATAR_PIXELS,
    HINT_COOLDOWN_SECONDS,
    HINT_LIFETIME_SECONDS,
    INTAKE_POLL_SECONDS,
    INTAKE_WAIT_SECONDS,
    MENTION_DM_MAX_PER_MESSAGE,
    RESUME_MAX_AGE_SECONDS,
)
from features.global_chat.delivery.engine import DeliveryQueue
from features.global_chat.delivery.jobs import Batch, BatchResult, DeliveryAction, DeliveryJob
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.registry import CUSTOM_DESIGNS, render_message
from features.global_chat.levels.experience import ExperienceService
from features.global_chat.levels.ranks import rank_of
from features.global_chat.message_flow.model import (
    ChatAuthor,
    ChatMessage,
    InviteCard,
    LinkCard,
    Mention,
    ReplyPreview,
    bot_identity,
    linked_media,
)
from features.global_chat.message_flow.store import MessageStore, continues
from features.global_chat.safety.cooldown import KeyedCooldown, MessageCooldowns
from features.global_chat.safety.duplicates import DuplicateGuard
from features.global_chat.safety.guards import (
    PRIORITY_CONTENT,
    PRIORITY_COOLDOWN,
    PRIORITY_DUPLICATE,
    PRIORITY_FOREIGN,
    PRIORITY_LENGTH,
    CooldownGuard,
    Guard,
    Verdict,
    content_guard,
    length_guard,
    prefix_command_guard,
)
from features.misc.builder.tasks import run_in_background

logger: Logger = logging.getLogger("discord")


@dataclass(slots=True)
class Draft:
    """What a message becomes while it is prepared: the build steps add to it, and may reject the message."""

    content: str
    files: list[OutgoingFile] = field(default_factory=list)
    media_urls: list[str] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    """What is stored about the attachments (no files, only their description)."""
    reply: ReplyPreview | None = None
    cards: list[LinkCard | InviteCard] = field(default_factory=list)
    status_avatar: OutgoingFile | None = None
    """The picture of the author with their online status on it (`None`: the plain picture is shown)."""
    status_icon: OutgoingFile | None = None
    """The same in the shape for a small round icon (see `AuthorPicture`)."""
    reply_to_id: int | None = None
    rejection: Verdict | None = None


BuildStep = Callable[[Message, GuildConfig, Draft], Awaitable[None]]
"""Prepares one part of a message (its media, the message it answers, previews of its links). The steps of a message run at
the same time; one that does not want the message sets `draft.rejection`."""

AfterDistribution = Callable[[MessageRecord, BatchResult], Awaitable[None] | None]
"""Called when a message was passed on to all servers (experience, statistics, achievements)."""


def _is_chat_message(message: Message) -> bool:
    """Whether a message is one the Global-Chat looks at: written by a person on a server, not by a bot or a webhook, and
    no system message (a join, a pin, ...)."""
    return (
        message.guild is not None
        and not message.author.bot
        and message.webhook_id is None
        and message.type in (DiscordMessageType.default, DiscordMessageType.reply)
    )


def _reached_a_server(statuses: Iterable[DeliveryStatus]) -> bool:
    """Whether at least one server got a copy of a message: only then it counts for its author."""
    return DeliveryStatus.SENT in statuses


class MessagePipeline:
    """What happens to a message that is written in a Global-Chat channel: check it, prepare it, hand it to the queue, and
    delete the original once every server has its copy.

    Nothing in it waits for the database (the servers, the languages and the statistics are in memory, messages are
    written behind) and the checks and steps that need time run at the same time.
    """

    def __init__(
        self,
        client: Client,
        registry: GuildRegistry,
        stats: StatsService,
        store: MessageStore,
        queue: DeliveryQueue,
        *,
        preferences: UserPreferences | None = None,
        experience: ExperienceService | None = None,
        cooldowns: MessageCooldowns | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the pipeline with the parts of the Global-Chat it works with."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._stats: StatsService = stats
        self._store: MessageStore = store
        self._queue: DeliveryQueue = queue
        self._preferences: UserPreferences = preferences or UserPreferences()
        self._experience: ExperienceService = experience or ExperienceService()
        self._clock: Callable[[], float] = clock
        self._hints: KeyedCooldown = KeyedCooldown(HINT_COOLDOWN_SECONDS, clock)
        self.cooldown_guard: CooldownGuard = CooldownGuard(
            cooldowns or MessageCooldowns(clock=clock),
            user_factor=lambda user_id: rank_of(self._experience.level_of(user_id)).cooldown_factor,
        )
        self.guards: list[tuple[int, Guard]] = []
        self.steps: list[BuildStep] = []
        self.after_distribution: list[AfterDistribution] = []
        self.mention_hook: Callable[[ChatMessage, MessageRecord, tuple[Mention, ...], BatchResult], None] | None = None
        """Called with a message that mentions users, once it was passed on, and where it went (see `MentionNotifier`)."""
        self.pending_by_author: dict[int, set[int]] = {}
        """The messages of every user that are still on their way to the servers."""
        self.add_guard(PRIORITY_FOREIGN, prefix_command_guard)
        self.add_guard(PRIORITY_LENGTH, length_guard)
        self.duplicate_guard: DuplicateGuard = DuplicateGuard(clock=clock)
        self.add_guard(PRIORITY_DUPLICATE, self.duplicate_guard)
        self.add_guard(PRIORITY_COOLDOWN, self.cooldown_guard)
        self.add_guard(PRIORITY_CONTENT, content_guard)

    def add_guard(self, priority: int, guard: Guard) -> None:
        """Add a check; the guards are asked from the smallest priority to the largest, the first to object decides."""
        self.guards.append((priority, guard))
        self.guards.sort(key=lambda entry: entry[0])

    #
    #                                       THE WAY OF A MESSAGE
    #

    async def handle(self, message: Message) -> None:
        """Look at a message that was written somewhere; if it is in a Global-Chat channel, pass it on."""
        received: float = self._clock()
        if not _is_chat_message(message):
            return

        config: GuildConfig | None = self._registry.for_channel(message.channel.id)
        if config is None or not config.receives:
            return  # a chat that is closed, broken or in a locked thread leaves its channel alone: a normal channel then

        verdict: Verdict | None = await self._check(message, config)
        if verdict is None and not await self._wait_for_room():
            verdict = Verdict("busy")
        if verdict is not None:
            await self._reject(message, config, verdict)
            return

        draft: Draft = await self._build(message, config)
        rejection = draft.rejection
        if rejection is not None:
            await self._reject(message, config, rejection)
            return

        self.duplicate_guard.remember(message)  # (it is on its way now: the next one is compared with it)
        chat, record, batch = self._distribute(message, config, draft, received)
        await self._finish(chat, record, batch, message, self._mentioned(message))

    async def _check(self, message: Message, config: GuildConfig) -> Verdict | None:
        """Ask the guards in order; the first that objects decides. A guard that crashes counts as an objection - a check
        that cannot be made is no permission."""
        for _, guard in self.guards:
            # noinspection PyBroadException
            try:
                verdict: Verdict | None = await guard(message, config)
            except Exception:
                logger.exception("A Global-Chat guard crashed")
                return Verdict("error")
            if verdict is not None:
                return verdict
        return None

    async def _wait_for_room(self) -> bool:
        """Slow the intake down while the queue is full instead of growing it without end; gives up after a while."""
        waited: float = 0.0
        while self._queue.saturated:
            if waited >= INTAKE_WAIT_SECONDS:
                return False
            await asyncio.sleep(INTAKE_POLL_SECONDS)
            waited += INTAKE_POLL_SECONDS
        return True

    async def _build(self, message: Message, config: GuildConfig) -> Draft:
        """Prepare the message: its text, its stickers and what the build steps add (all of them at the same time)."""
        nicknames: dict[int, str] = self._preferences.nicknames(user.id for user in message.mentions)
        draft: Draft = Draft(content=message_text(message, nicknames))
        for sticker in message.stickers:
            if sticker.format is StickerFormatType.lottie:
                draft.rejection = Verdict("sticker")
            else:
                draft.media_urls.append(sticker.url)
                draft.attachments.append({"kind": "url", "source": "sticker", "url": sticker.url})

        results = await asyncio.gather(*(step(message, config, draft) for step in self.steps), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                logger.error("A Global-Chat build step crashed", exc_info=result)
                draft.rejection = draft.rejection or Verdict("error")
        return draft

    def _distribute(
        self, message: Message, config: GuildConfig, draft: Draft, received: float
    ) -> tuple[ChatMessage, MessageRecord, Batch]:
        """Store the message, make what every server gets (once per language) and put one job per server into the queue."""
        message_id: int = new_message_id()
        worth: int = self._experience.award(message)
        # (the level as it is with this message, which says so if it is the one that reaches it)
        level, level_up = self._experience.level_with(message.author.id, message_id, worth)
        author: ChatAuthor = self._preferences.as_shown(
            ChatAuthor(
                message.author.id,
                message.author.global_name or message.author.name,
                message.author.display_avatar.replace(size=AUTHOR_AVATAR_PIXELS, static_format="png").url,
                message.author.name,
                level=level,
                level_up=level_up,
            )
        )
        chat: ChatMessage = ChatMessage(
            message_id=message_id,
            author=author,
            content=draft.content,
            origin=shown_server(config, self._stats.get(config.guild_id)),
            invite_url=shown_invite(config, self._stats.get(config.guild_id)),
            files=tuple(draft.files),
            media_urls=tuple(draft.media_urls),
            link_media=linked_media(draft.attachments),
            reply=draft.reply,
            cards=tuple(draft.cards),
            avatar_file=draft.status_avatar,
            avatar_icon_file=draft.status_icon,
            bot=bot_identity(self._client.user),
        )
        record: MessageRecord = MessageRecord(
            id=message_id,
            type=MessageType.USER,
            author_id=author.user_id,
            origin_guild_id=config.guild_id,
            origin_channel_id=message.channel.id,
            origin_message_id=message.id,
            content=draft.content,
            attachments=draft.attachments or None,
            reply_to_id=draft.reply_to_id,
            status=MessageStatus.PENDING,
            created_at=utc_now(),
            xp=worth,
        )
        chat = replace(chat, follows_author=continues(self._store.latest, record))
        self._experience.expect(record)
        self._store.add_message(record)
        self.pending_by_author.setdefault(author.user_id, set()).add(message_id)

        return chat, record, self._enqueue(chat, self._registry.active(), received)

    def _enqueue(self, chat: ChatMessage, targets: Sequence[GuildConfig], received_at: float | None) -> Batch:
        """Make what every server gets (once per design and language) and put one job per server into the queue."""
        outgoing: dict[tuple[MessageDesign, SupportedLanguage, CustomTemplate | None], OutgoingMessage] = {}
        jobs: list[DeliveryJob] = []
        for target in targets:
            # (only the custom designs differ from server to server; servers with the same template share a message)
            design: MessageDesign = target.shown_design
            template: CustomTemplate | None = target.custom if design in CUSTOM_DESIGNS else None
            key = (design, target.language, template)
            if key not in outgoing:
                outgoing[key] = render_message(design, chat, target.language, template)
            jobs.append(
                DeliveryJob(target.guild_id, chat.message_id, DeliveryAction.SEND, QueuePriority.USER_MESSAGE, outgoing[key])
            )
        return self._queue.enqueue_batch(chat.message_id, jobs, received_at=received_at)

    @staticmethod
    def _mentioned(message: Message) -> tuple[Mention, ...]:
        """The users a message mentions that are to be told about it: no bot, not the author, nobody twice, and not more than
        `MENTION_DM_MAX_PER_MESSAGE`. (A mention does not ping on the other servers: the message is sent by a webhook.)"""
        found: dict[int, Mention] = {}
        for user in message.mentions:
            if not user.bot and user.id != message.author.id:
                found.setdefault(user.id, Mention(user.id, isinstance(user, Member)))
        return tuple(found.values())[:MENTION_DM_MAX_PER_MESSAGE]

    async def _finish(
        self, chat: ChatMessage, record: MessageRecord, batch: Batch, original: Message, mentioned: tuple[Mention, ...]
    ) -> None:
        """Wait until every server was served, then delete the original and tell whoever wants to know.

        If the bot stops first, the original stays and the message is resumed at the next start.
        """
        result: BatchResult = await batch.wait()

        self._store.mark_distributed(record.id)
        if record.author_id is not None:
            self._forget_pending(record.author_id, record.id)
        reached: bool = _reached_a_server(outcome.status for outcome in result.outcomes.values())
        self._experience.settle(record, reached=reached)
        await self._delete(original)

        mention_hook = self.mention_hook
        if mentioned and mention_hook is not None:
            # noinspection PyBroadException
            try:
                mention_hook(chat, record, mentioned, result)
            except Exception:
                logger.exception("A Global-Chat mention notification failed")

        for hook in self.after_distribution:
            # noinspection PyBroadException
            try:
                outcome = hook(record, result)
                if inspect.isawaitable(outcome):
                    await outcome
            except Exception:
                logger.exception("A Global-Chat hook failed after a message was passed on")

    def _forget_pending(self, author_id: int, message_id: int) -> None:
        pending: set[int] | None = self.pending_by_author.get(author_id)
        if pending is not None:
            pending.discard(message_id)
            if not pending:
                del self.pending_by_author[author_id]

    #
    #                                       REJECTING
    #

    async def _reject(self, message: Message, config: GuildConfig, verdict: Verdict) -> None:
        """Turn a message down: delete it (unless it is only held) and tell the user why - once in a while, not always."""
        if not verdict.keep_message:
            await self._delete(message)

        if verdict.hint_key is None or self._hints.remaining(message.author.id) > 0:
            return

        self._hints.start(message.author.id)
        variables: dict[str, Any] = {"mention": message.author.mention, **verdict.variables}
        text: str = translate(config.language, f"global_chat.hint.{verdict.hint_key}", **variables)
        try:
            await message.channel.send(
                text, delete_after=HINT_LIFETIME_SECONDS, allowed_mentions=ping_only(message.author.id)
            )
        except Forbidden, HTTPException:
            logger.info("Could not send a hint in channel %s", message.channel.id)

    @staticmethod
    async def _delete(message: Message) -> None:
        """Delete the original message of a user - it may be gone already, or the bot may lack the permission."""
        try:
            await message.delete()
        except NotFound, Forbidden, HTTPException:
            logger.info("Could not delete message %s of the Global-Chat channel", message.id)

    #
    #                                       RESUMING
    #

    async def resume_pending(self) -> int:
        """Pick up the messages the bot did not finish before it stopped: they are sent to the servers that did not get them
        yet, and their originals are deleted. Messages older than `RESUME_MAX_AGE_SECONDS` are given up. Returns how many
        were resumed."""
        oldest: Any = utc_now() - timedelta(seconds=RESUME_MAX_AGE_SECONDS)
        stale: list[int] = []
        resumed: int = 0

        for record in await pending_messages():
            if record.created_at < oldest or record.author_id is None:
                stale.append(record.id)
                if record.author_id is not None:  # (given up - what reached a server before the stop counts all the same)
                    sent = await get_deliveries(record.id)
                    self._experience.settle(record, reached=_reached_a_server(delivery.status for delivery in sent))
                continue
            self._experience.expect(record)
            run_in_background(self._resume(record))
            resumed += 1

        await set_messages_status(stale, MessageStatus.DISTRIBUTED)
        return resumed

    async def _resume(self, record: MessageRecord) -> None:
        """Send one unfinished message to the servers that have no copy of it yet."""
        author_id = record.author_id
        assert author_id is not None
        before = await get_deliveries(record.id)  # (what was sent before the bot stopped)
        done: set[int] = {delivery.guild_id for delivery in before}
        targets: list[GuildConfig] = [config for config in self._registry.active() if config.guild_id not in done]

        user = self._client.get_user(author_id)
        level, level_up = self._experience.level_with(author_id, record.id, record.xp)  # (as the other servers got it)
        author: ChatAuthor = self._preferences.as_shown(
            ChatAuthor(
                author_id,
                (user.global_name or user.name) if user is not None else "?",
                user.display_avatar.url if user is not None else None,
                user.name if user is not None else None,
                level=level,
                level_up=level_up,
            )
        )
        origin_config: GuildConfig | None = self._registry.get(record.origin_guild_id) if record.origin_guild_id else None
        origin_stats: ServerStats | None = self._stats.get(record.origin_guild_id) if record.origin_guild_id else None
        chat: ChatMessage = ChatMessage(
            message_id=record.id,
            author=author,
            content=record.content,
            origin=shown_server(origin_config, origin_stats),
            invite_url=shown_invite(origin_config, origin_stats),
            media_urls=tuple(str(item["url"]) for item in record.attachments or () if item.get("url")),
            link_media=linked_media(record.attachments),
            follows_author=continues(await self._store.message_before(record.id), record),
            bot=bot_identity(self._client.user),
        )
        result: BatchResult = await self._enqueue(chat, targets, None).wait()

        self._store.mark_distributed(record.id)
        statuses = (*(delivery.status for delivery in before), *(outcome.status for outcome in result.outcomes.values()))
        self._experience.settle(record, reached=_reached_a_server(statuses))  # (it was not counted before)
        await self._delete_origin(record)

    async def _delete_origin(self, record: MessageRecord) -> None:
        """Delete the original of a resumed message, if it still exists."""
        channel_id: int | None = record.origin_channel_id
        message_id: int | None = record.origin_message_id
        if channel_id is None or message_id is None:
            return

        message = partial_message(self._client, channel_id, message_id)
        if message is None:
            return

        try:
            await message.delete()
        except NotFound, Forbidden, HTTPException:
            logger.info("Could not delete the original of resumed message %s", record.id)
