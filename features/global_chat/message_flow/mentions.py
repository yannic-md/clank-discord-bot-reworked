import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from logging import Logger

from discord import AllowedMentions, Client, File, Forbidden, HTTPException, NotFound
from discord.ui import LayoutView, View

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.db.repositories.language.user_language_repository import get_user_language
from core.enums.global_chat import MessageStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.sanitize import shorten
from features.global_chat.config import MENTION_DM_COOLDOWN_SECONDS, MENTION_DM_MAX_QUEUED, MENTION_DM_PACING_SECONDS
from features.global_chat.delivery.jobs import BatchResult
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.container import render_container
from features.global_chat.designs.shared import plain_title
from features.global_chat.message_flow.model import ChatMessage, Mention
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.safety.cooldown import KeyedCooldown

logger: Logger = logging.getLogger("discord")

NOTE_LIMIT: int = 500  # characters of the line above the copy in the DM
NAME_LIMIT: int = 80  # characters of the name of the author and of the server in the text of the DM


@dataclass(frozen=True, slots=True)
class _Notice:
    """A mention that somebody is to be told about."""

    recipient_id: int
    chat: ChatMessage
    jump_url: str | None


class MentionNotifier:
    """Tells a user by DM when somebody mentions them in the Global-Chat - with a line that says who and where, the link to
    the message on the server of the user and a full copy of the message, as a server would show it (in the language of
    the user) - because a mention does not ping across servers.

    It is a courtesy: a separate low-priority worker sends them one by one (never in the way of the queue), a user gets at
    most one every `MENTION_DM_COOLDOWN_SECONDS`, one message tells at most `MENTION_DM_MAX_PER_MESSAGE` users (see the
    pipeline) and closed DMs are no error. Users who switched it off, banned users and the like are filtered by the
    functions in `filters`. A message that was deleted before its DM goes out is not told about.
    """

    def __init__(
        self, client: Client, registry: GuildRegistry, store: MessageStore, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Create it; `start` starts the worker. `store` tells whether a message was deleted."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._store: MessageStore = store
        self._cooldown: KeyedCooldown = KeyedCooldown(MENTION_DM_COOLDOWN_SECONDS, clock)
        self._notices: asyncio.Queue[_Notice] = asyncio.Queue(maxsize=MENTION_DM_MAX_QUEUED)
        self._task: asyncio.Task[None] | None = None
        self.filters: list[Callable[[int, int], bool]] = []
        """Each is asked `(recipient, author)` and returns `False` to keep the notification away (the user turned it off,
        one of the two is banned)."""

    def start(self) -> None:
        """Start the worker."""
        if self._task is None:
            self._task = asyncio.create_task(self._work())

    async def stop(self) -> None:
        """Stop the worker; the notices that wait are dropped."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def schedule(
        self, chat: ChatMessage, record: MessageRecord, mentioned: tuple[Mention, ...], result: BatchResult
    ) -> None:
        """A message was passed on: tell the users it mentions (the ones that are to be told)."""
        for mention in mentioned:
            if mention.user_id == chat.author.user_id:
                continue
            if not all(allowed(mention.user_id, chat.author.user_id) for allowed in self.filters):
                continue
            if self._cooldown.remaining(mention.user_id) > 0:
                continue

            self._cooldown.start(mention.user_id)
            jump: str | None = self._jump_url(record, result) if mention.on_origin else None
            try:
                self._notices.put_nowait(_Notice(mention.user_id, chat, jump))
            except asyncio.QueueFull:
                logger.info("Dropped a mention notification: %d are waiting already", MENTION_DM_MAX_QUEUED)

    def _jump_url(self, record: MessageRecord, result: BatchResult) -> str | None:
        """The link to the message on the server it was written on (where a user who is mentioned has their copy)."""
        if record.origin_guild_id is None:
            return None

        config: GuildConfig | None = self._registry.get(record.origin_guild_id)
        outcome = result.outcomes.get(record.origin_guild_id)
        if config is None or outcome is None or outcome.webhook_message_id is None:
            return None
        channel: int = config.thread_id or config.channel_id
        return f"https://discord.com/channels/{config.guild_id}/{channel}/{outcome.webhook_message_id}"

    async def _work(self) -> None:
        """Send the notices one by one, with a pause between them."""
        while True:
            notice: _Notice = await self._notices.get()
            # noinspection PyBroadException
            try:
                await self._send(notice)
            except Exception:
                logger.exception("Could not send a mention notification")
            await asyncio.sleep(MENTION_DM_PACING_SECONDS)

    async def _send(self, notice: _Notice) -> None:
        """Send one DM; a user who does not take DMs is not told."""
        language: SupportedLanguage = await get_user_language(notice.recipient_id)
        user = self._client.get_user(notice.recipient_id)
        if user is None:
            try:
                user = await self._client.fetch_user(notice.recipient_id)
            except NotFound, HTTPException:
                return

        origin = notice.chat.origin
        server: str = plain_title(origin.name)[:NAME_LIMIT] if origin is not None else ""
        server = server or translate(language, "global_chat.mention_dm.unknown_server")
        text: str = translate(
            language,
            "global_chat.mention_dm.message",
            author=plain_title(notice.chat.author.name)[:NAME_LIMIT],
            server=server,
        )
        if notice.jump_url is not None:
            text += " " + translate(language, "global_chat.mention_dm.jump", url=notice.jump_url)

        # the message itself is the copy that a server would show (in the default design and the language of the user)
        copy: OutgoingMessage = render_container(notice.chat, language, heading=shorten(text, NOTE_LIMIT))
        view: LayoutView | View | None = copy.view
        assert isinstance(view, LayoutView)  # (the container design)
        files: list[File] = [file.to_discord() for file in copy.files]

        # looked at last: a message can be deleted while it is on its way to the servers or while its DM waits its turn
        record: MessageRecord | None = await self._store.message(notice.chat.message_id)
        if record is not None and record.status is MessageStatus.DELETED:
            self._cooldown.start(notice.recipient_id, 0.0)  # (nobody was told: the next mention may tell them)
            return

        try:
            await user.send(view=view, files=files, allowed_mentions=AllowedMentions.none())
        except Forbidden, HTTPException:
            return  # DMs are closed, or Discord refused: nobody is the worse for it
