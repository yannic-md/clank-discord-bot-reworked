from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum

from core.db.repositories.global_chat.message_repository import (
    DeliveryRecord,
    MessageRecord,
    messages_of_user,
    record_deletion,
    record_edit,
)
from core.enums.global_chat import (
    DeliveryStatus,
    GuildStatus,
    MessageDesign,
    MessageStatus,
    MessageType,
    QueuePriority,
)
from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.ids import utc_now
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.sanitize import safe_text
from features.global_chat.config import EDIT_WINDOW_SECONDS, MESSAGE_MAX_LENGTH, RECENT_MESSAGES_SHOWN
from features.global_chat.delivery.engine import DeliveryQueue
from features.global_chat.delivery.jobs import Batch, DeliveryAction, DeliveryJob
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.registry import CUSTOM_DESIGNS, DEFAULT_DESIGN, render_message
from features.global_chat.message_flow.model import ChatMessage, InviteCard, LinkCard
from features.global_chat.message_flow.rebuild import Rebuilder
from features.global_chat.message_flow.store import MessageStore, continues
from features.global_chat.safety.guards import Verdict

TextCheck = Callable[[str, int], Awaitable[Verdict | None]]
"""A check a text has to pass before it is shown (the word filter, the link protection), told the text and its author."""


CardBuilder = Callable[[str, int], Awaitable[tuple[tuple[str, ...], tuple[LinkCard | InviteCard, ...]]]]
"""Makes the previews of the links and invites of a text: `(media, cards)`, told the text and its author."""


class ActionStatus(StrEnum):
    """How an edit or a delete of a message ended."""

    DONE = "done"
    NOT_FOUND = "not_found"
    NOT_YOURS = "not_yours"
    PENDING = "pending"
    """The message is still on its way to the servers."""
    TOO_OLD = "too_old"
    """The time to edit it is over."""
    REJECTED = "rejected"
    """The new text did not pass the checks (see `ActionResult.verdict`)."""


@dataclass(frozen=True, slots=True)
class ActionResult:
    """What came of an action: the status and, for a rejected text, why."""

    status: ActionStatus
    verdict: Verdict | None = None


class MessageActions:
    """Changes messages that are out on the servers: a user edits or deletes their own, and the team deletes any
    (see `delete_everywhere`). Everything goes through the delivery queue, so the copies on all servers follow."""

    def __init__(self, registry: GuildRegistry, store: MessageStore, queue: DeliveryQueue, rebuilder: Rebuilder) -> None:
        """Create it with the parts it works with."""
        self._registry: GuildRegistry = registry
        self._store: MessageStore = store
        self._queue: DeliveryQueue = queue
        self._rebuilder: Rebuilder = rebuilder
        self.text_checks: list[TextCheck] = []
        self.taken_down_listeners: list[Callable[[MessageRecord, bool], None]] = []
        """Each is told a message somebody else than its author deleted (the team), and whether a server had got it: what it
        was rewarded with goes."""
        self.card_builder: CardBuilder | None = None

    #
    #                                       WHAT THE USER CAN CHANGE
    #

    @staticmethod
    async def choices(user_id: int) -> list[MessageRecord]:
        """The recent messages of a user that an edit or a delete can be about: the ones that are on all servers already or
        still on their way there."""
        found: list[MessageRecord] = await messages_of_user(user_id, RECENT_MESSAGES_SHOWN)
        return [
            record
            for record in found
            if record.type is MessageType.USER and record.status in (MessageStatus.PENDING, MessageStatus.DISTRIBUTED)
        ]

    async def _own(self, user_id: int, message_id: int) -> tuple[MessageRecord | None, ActionStatus | None]:
        """The message if it is one of the user's that can be changed, otherwise why not."""
        record: MessageRecord | None = await self._store.message(message_id)
        if record is None or record.status is MessageStatus.DELETED or record.type is not MessageType.USER:
            return None, ActionStatus.NOT_FOUND
        if record.author_id != user_id:
            return None, ActionStatus.NOT_YOURS
        return record, None

    async def delete_own(self, user_id: int, message_id: int) -> ActionResult:
        """Delete one of the user's own messages on all servers (any time while it is kept)."""
        record, problem = await self._own(user_id, message_id)
        if record is None:
            assert problem is not None
            return ActionResult(problem)

        await self.delete_everywhere(record, deleted_by=user_id, reason="user", priority=QueuePriority.OWN_EDIT_DELETE)
        return ActionResult(ActionStatus.DONE)

    async def edit_own(self, user_id: int, message_id: int, text: str) -> ActionResult:
        """Edit one of the user's own messages on all servers (within `EDIT_WINDOW_SECONDS`). The new text has to pass the
        same checks as a new message."""
        record, problem = await self._own(user_id, message_id)
        if record is None:
            assert problem is not None
            return ActionResult(problem)
        if record.status is MessageStatus.PENDING:
            return ActionResult(ActionStatus.PENDING)
        if utc_now() - record.created_at > timedelta(seconds=EDIT_WINDOW_SECONDS):
            return ActionResult(ActionStatus.TOO_OLD)

        content: str = safe_text(text)
        if not content and not record.attachments:
            return ActionResult(ActionStatus.REJECTED, Verdict("empty"))
        if len(content) > MESSAGE_MAX_LENGTH:
            return ActionResult(ActionStatus.REJECTED, Verdict("too_long", {"limit": MESSAGE_MAX_LENGTH}))
        for check in self.text_checks:
            verdict: Verdict | None = await check(content, user_id)
            if verdict is not None:
                return ActionResult(ActionStatus.REJECTED, verdict)

        await self._store.flush()
        await record_edit(record.id, content, utc_now())
        card_builder = self.card_builder
        media, cards = await card_builder(content, user_id) if card_builder is not None else ((), ())
        chat: ChatMessage = await self._rebuilder.chat(
            record, content=content, for_edit=True, with_reply=True, extra_media=media, cards=cards
        )
        follows: bool = continues(await self._store.message_before(record.id), record)
        await self._send_edit(record, replace(chat, follows_author=follows))
        return ActionResult(ActionStatus.DONE)

    #
    #                                       THE COPIES
    #

    async def _copies(self, message_id: int) -> dict[int, DeliveryRecord | None]:
        """The servers that have a copy of a message (what is stored about it) or are about to get one (`None`) - the ones
        that can still be reached."""
        copies: dict[int, DeliveryRecord | None] = {}
        for sent in await self._store.deliveries_of(message_id):
            if sent.status is DeliveryStatus.SENT and sent.webhook_message_id is not None:
                copies[sent.guild_id] = sent
        for guild_id in self._queue.unfinished_send_guilds(message_id):
            copies.setdefault(guild_id, None)

        reachable: dict[int, DeliveryRecord | None] = {}
        for guild_id, delivery in copies.items():
            config: GuildConfig | None = self._registry.get(guild_id)
            if config is not None and config.status is not GuildStatus.BROKEN:
                reachable[guild_id] = delivery
        return reachable

    def _sent_as(self, message_id: int, config: GuildConfig, delivery: DeliveryRecord | None) -> tuple[MessageDesign, bool]:
        """The design a copy was sent in - or is about to be, while it is still on its way - and whether it carries the
        picture with the online status."""
        if delivery is not None:
            return delivery.design, delivery.status_avatar

        payload: object = self._queue.unfinished_send_payload(message_id, config.guild_id)
        # `_copies` only gives a server without a delivery while a rendered message is on its way to it
        assert isinstance(payload, OutgoingMessage) and payload.design is not None
        return payload.design, payload.status_avatar

    async def _send_edit(self, record: MessageRecord, chat: ChatMessage) -> Batch:
        """Edit the copies of a message on every server that has one, each in the language of the server and in the design
        the copy was sent in (a message cannot switch from an embed to components)."""
        copies: dict[int, DeliveryRecord | None] = await self._copies(record.id)
        outgoing: dict[tuple[MessageDesign, SupportedLanguage, bool, CustomTemplate | None], OutgoingMessage] = {}
        jobs: list[DeliveryJob] = []
        for guild_id, delivery in copies.items():
            config = self._registry.get(guild_id)
            assert config is not None  # `_copies` only gives servers that are connected
            design, attached = self._sent_as(record.id, config, delivery)
            template: CustomTemplate | None = config.custom if design in CUSTOM_DESIGNS else None
            key: tuple[MessageDesign, SupportedLanguage, bool, CustomTemplate | None] = (
                design,
                config.language,
                attached,
                template,
            )
            if key not in outgoing:
                # (a copy that is a message of embeds stays one, should the template not fit it any more)
                fallback = MessageDesign.CLASSIC if design is MessageDesign.CUSTOM_EMBED else DEFAULT_DESIGN
                shown: ChatMessage = replace(chat, avatar_attached=attached)
                outgoing[key] = render_message(design, shown, config.language, template, fallback=fallback)
            copy_id: int | None = delivery.webhook_message_id if delivery is not None else None
            jobs.append(
                DeliveryJob(guild_id, record.id, DeliveryAction.EDIT, QueuePriority.OWN_EDIT_DELETE, outgoing[key], copy_id)
            )
        return self._queue.enqueue_batch(record.id, jobs)

    async def delete_everywhere(
        self, record: MessageRecord, *, deleted_by: int | None, reason: str | None, priority: QueuePriority
    ) -> Batch:
        """Delete a message on all servers: it is marked as deleted (who, why), the copies that did not start are taken back
        and the others are deleted - each server as soon as its copy exists. Returns the batch of the deletions."""
        await self._store.flush()
        await record_deletion(record.id, deleted_by, reason, utc_now())
        self._store.forget(record.id)
        self._queue.cancel_unsent(record.id)

        copies: dict[int, DeliveryRecord | None] = await self._copies(record.id)
        jobs: list[DeliveryJob] = [
            DeliveryJob(
                guild_id,
                record.id,
                DeliveryAction.DELETE,
                priority,
                copy_id=delivery.webhook_message_id if delivery is not None else None,
            )
            for guild_id, delivery in copies.items()
        ]
        batch: Batch = self._queue.enqueue_batch(record.id, jobs)

        if record.status is not MessageStatus.DELETED and deleted_by != record.author_id:
            sent: list[DeliveryRecord] = await self._store.deliveries_of(record.id)
            reached: bool = any(delivery.status is DeliveryStatus.SENT for delivery in sent)
            for listener in self.taken_down_listeners:
                listener(record, reached)
        return batch
