from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

import aiohttp
from discord import AllowedMentions, Client, File, Forbidden, HTTPException, NotFound, Object, Webhook, WebhookMessage
from discord.ui import LayoutView
from discord.utils import MISSING

from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.delivery.jobs import (
    DeliveryAction,
    DeliveryError,
    DeliveryJob,
    MessageGoneError,
    PermanentError,
    RateLimitedError,
    TargetGoneError,
    TransientError,
)
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.delivery.threads import ThreadWatcher

UNKNOWN_CHANNEL: int = 10003
UNKNOWN_MESSAGE: int = 10008
INVALID_FORM_BODY: int = 50035
UNKNOWN_WEBHOOK: int = 10015
DEFAULT_RETRY_AFTER_SECONDS: float = 5.0

T = TypeVar("T")


def to_delivery_error(error: BaseException) -> DeliveryError:
    """What a failed request to Discord means for the queue.

    A webhook or channel that does not exist (404) or a token that is not valid (401) will never work again - the
    server is disabled at once. A 403 may be a permission that an admin changes for a moment, so it only counts as a
    strike. A 429 pauses the server, a 5xx or a network error is tried again later, anything else Discord refused for
    the message itself (a payload it does not take) and trying again would not change that.
    """
    if isinstance(error, NotFound):
        if error.code == UNKNOWN_MESSAGE:
            return MessageGoneError("message_missing")
        return TargetGoneError(f"not_found_{error.code}", definitive=True)

    if isinstance(error, Forbidden):
        return TargetGoneError("forbidden", definitive=False)

    if isinstance(error, HTTPException):
        if error.status == 401:
            return TargetGoneError("invalid_token", definitive=True)
        if error.status == 429:
            header: str | None = error.response.headers.get("Retry-After")
            try:
                return RateLimitedError(float(header) if header is not None else DEFAULT_RETRY_AFTER_SECONDS)
            except ValueError:
                return RateLimitedError(DEFAULT_RETRY_AFTER_SECONDS)
        if error.status >= 500:
            return TransientError(f"http_{error.status}")
        return PermanentError(f"http_{error.status}_{error.code}")

    return TransientError(type(error).__name__)


class CopyResolver(Protocol):
    """Finds the copy of a message on a server - the delivery of an edit or a delete needs its Discord message ID."""

    async def webhook_message_id(self, message_id: int, guild_id: int) -> int | None:
        """The Discord message ID of the copy of a Global-Chat message on a server, `None` if there is none."""
        ...


class WebhookSender:
    """Does the jobs of the delivery queue on Discord: sends, edits and deletes the copies through the webhook of a server.

    Never pings anybody (`AllowedMentions.none()`), and translates whatever Discord answers into the errors the queue
    understands (see `to_delivery_error`).
    """

    def __init__(self, client: Client, registry: GuildRegistry, copies: CopyResolver, threads: ThreadWatcher) -> None:
        """Create a sender; `registry` knows the webhook of every server, `copies` finds the copy an edit is about and
        `threads` looks after the servers whose chat runs in a thread."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._copies: CopyResolver = copies
        self._threads: ThreadWatcher = threads
        self._webhooks: dict[int, tuple[tuple[int, str], Webhook]] = {}

    def _webhook(self, config: GuildConfig) -> Webhook:
        """The `Webhook` of a server, made once and made again if the server got a new one."""
        identity: tuple[int, str] = (config.webhook_id, config.webhook_token)
        cached = self._webhooks.get(config.guild_id)
        if cached is None or cached[0] != identity:
            webhook: Webhook = Webhook.partial(config.webhook_id, config.webhook_token, client=self._client)
            self._webhooks[config.guild_id] = cached = (identity, webhook)
        return cached[1]

    async def deliver(self, job: DeliveryJob) -> int | None:
        """Do the job. Returns the Discord message ID of the copy a send made, `None` for anything else.

        Raises:
            DeliveryError: Discord refused or could not be reached (see `to_delivery_error`).
        """
        config: GuildConfig | None = self._registry.get(job.guild_id)
        if config is None:
            raise TargetGoneError("not_connected", definitive=True)

        webhook: Webhook = self._webhook(config)
        thread_id: int | None = config.thread_id
        thread: Any = Object(id=thread_id) if thread_id is not None else MISSING
        try:
            if job.action is DeliveryAction.SEND:
                return await self._in_thread(config, lambda: self._send(webhook, job, thread), prepare=True)
            await self._in_thread(config, lambda: self._change(webhook, job, thread), prepare=False)
            return None
        except DeliveryError, NotImplementedError:
            raise
        except (HTTPException, aiohttp.ClientError, TimeoutError) as error:
            raise to_delivery_error(error) from error

    async def _in_thread(self, config: GuildConfig, call: Callable[[], Awaitable[T]], *, prepare: bool) -> T:
        """Do `call`. If the chat runs in a thread, an archived one is unarchived first (when a message is sent) and again if
        Discord refuses because it was archived meanwhile; a locked one is not sent to (`TargetPausedError`)."""
        if config.thread_id is None:
            return await call()

        if prepare:
            await self._threads.prepare(config)
        try:
            return await call()
        except HTTPException as error:
            # a thread that is archived or locked answers 400: look at the thread to see which of the two it is
            if error.status != 400 or not await self._threads.recover(config):
                raise
            return await call()

    @staticmethod
    async def _send(webhook: Webhook, job: DeliveryJob, thread: Any) -> int:
        payload: OutgoingMessage = job.payload
        files: list[File] = [file.to_discord() for file in payload.files]
        arguments: dict[str, Any] = {
            "content": payload.content or MISSING,
            "username": payload.username or MISSING,
            "avatar_url": payload.avatar_url or MISSING,
            "embeds": list(payload.embeds) or MISSING,
            "view": payload.view or MISSING,
            "files": files or MISSING,
            "allowed_mentions": AllowedMentions.none(),
            "thread": thread,
            "wait": True,
        }
        try:
            message: WebhookMessage | None = await webhook.send(**arguments)
        except HTTPException as error:
            # a name Discord does not take must not cost a server the message: it is sent under the name of the webhook
            if payload.username is None or error.code != INVALID_FORM_BODY or "username" not in error.text.lower():
                raise
            arguments["username"] = MISSING
            arguments["files"] = [file.to_discord() for file in payload.files] or MISSING  # (a file is used up)
            message = await webhook.send(**arguments)
        assert message is not None  # `wait=True`
        return message.id

    async def _change(self, webhook: Webhook, job: DeliveryJob, thread: Any) -> None:
        """Edit or delete the copy of the job's message on the server."""
        copy_id: int | None = job.copy_id or await self._copies.webhook_message_id(job.message_id, job.guild_id)
        if copy_id is None:
            if job.action is DeliveryAction.DELETE:
                return  # it never reached this server: nothing to delete
            raise MessageGoneError("no_copy")

        if job.action is DeliveryAction.DELETE:
            try:
                await webhook.delete_message(copy_id, thread=thread)
            except NotFound as error:
                if error.code != UNKNOWN_MESSAGE:
                    raise
            return

        payload: OutgoingMessage = job.payload
        arguments: dict[str, Any] = {
            "content": payload.content if payload.view is None else MISSING,
            "embeds": list(payload.embeds) or MISSING,
            "view": payload.view or MISSING,
            "allowed_mentions": AllowedMentions.none(),
            "thread": thread,
        }
        if isinstance(payload.view, LayoutView):  # a layout has no text and no embeds: a copy that had some loses them
            arguments["content"], arguments["embeds"] = None, []
        await webhook.edit_message(copy_id, **arguments)
