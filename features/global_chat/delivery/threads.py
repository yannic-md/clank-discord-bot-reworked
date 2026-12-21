import logging
from collections.abc import Mapping
from dataclasses import dataclass
from logging import Logger
from typing import Any

from discord import Client, Forbidden, HTTPException, Thread

from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.delivery.jobs import TargetGoneError, TargetPausedError, TransientError

logger: Logger = logging.getLogger("discord")


@dataclass(slots=True)
class ThreadState:
    """What is known about the thread a Global-Chat runs in."""

    archived: bool = False
    locked: bool = False


class ThreadWatcher:
    """Keeps an eye on the threads that Global-Chats run in, so messages can still be delivered to them.

    - A thread that was **archived** is **unarchived** when something is to be delivered to it (a thread that nobody
      writes in archives itself after a while - that must not stop the chat).
    - A thread that is **locked** is not sent to at all, and nothing counts against the server for that, until the lock
      is lifted again. The server is left out of the receivers (`GuildConfig.thread_locked`) the moment the lock is known.

    The state is read once at the start, then kept up to date by the gateway (`update`) and by what Discord answers.
    """

    def __init__(self, client: Client, registry: GuildRegistry) -> None:
        """Create it without any state (see `load`)."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._states: dict[int, ThreadState] = {}

    def state(self, guild_id: int) -> ThreadState:
        """What is known about the thread of a server (an open thread if nothing is known)."""
        return self._states.get(guild_id) or ThreadState()

    def update(self, guild_id: int, *, archived: bool, locked: bool) -> None:
        """Remember the state of a thread, and leave the server out of the receivers while the thread is locked."""
        self._states[guild_id] = ThreadState(archived, locked)
        self._registry.set_thread_locked(guild_id, locked)

    def mark_locked(self, guild_id: int) -> None:
        """Discord said that the thread is locked."""
        self.update(guild_id, archived=self.state(guild_id).archived, locked=True)

    def track(self, config: GuildConfig, thread: Thread | None) -> None:
        """A chat was set up: remember the state of its thread - a chat that runs in a channel has none."""
        if thread is None:
            self.forget(config.guild_id)
        else:
            self.update(config.guild_id, archived=thread.archived, locked=thread.locked)

    def forget(self, guild_id: int) -> None:
        """A server left or runs in a channel now: its thread is not watched any more."""
        self._states.pop(guild_id, None)

    def on_thread_update(self, thread_id: int, data: Mapping[str, Any]) -> None:
        """The gateway reported a change of a thread (`on_raw_thread_update`): if a chat runs in it, note its state."""
        config: GuildConfig | None = self._registry.for_channel(thread_id)
        if config is None or config.thread_id is None:
            return

        metadata: Mapping[str, Any] = data.get("thread_metadata") or {}
        self.update(config.guild_id, archived=bool(metadata.get("archived")), locked=bool(metadata.get("locked")))

    async def load(self) -> None:
        """Read the state of every thread a chat runs in (one that cannot be read now is found out when it is sent to)."""
        for config in self._registry.all():
            if config.thread_id is None:
                continue
            try:
                await self.refresh(config)
            except HTTPException, TransientError:
                logger.info("Could not read the thread of the Global-Chat of server %s", config.guild_id)

    async def refresh(self, config: GuildConfig) -> Thread:
        """Ask Discord for the thread of a chat and remember its state.

        Raises:
            NotFound: The thread does not exist any more.
            TransientError: The channel is no thread.
        """
        thread = await self._client.fetch_channel(config.channel_id)
        if not isinstance(thread, Thread):
            raise TransientError("not_a_thread")

        self.update(config.guild_id, archived=thread.archived, locked=thread.locked)
        return thread

    async def prepare(self, config: GuildConfig) -> None:
        """Make the thread of a chat ready for a message: refuse if it is locked, unarchive it if it is archived.

        Raises:
            TargetPausedError: The thread is locked.
        """
        state: ThreadState = self.state(config.guild_id)
        if state.locked:
            raise TargetPausedError("thread_locked")
        if state.archived:
            await self.recover(config)

    async def recover(self, config: GuildConfig) -> bool:
        """Look at the thread itself and, if it is archived, unarchive it. Returns whether the thread is open again (the
        message can be tried once more); `False` if there was nothing to open - the problem is another one.

        Raises:
            TargetPausedError: The thread is locked - only a moderator can unlock it, so nothing is sent until then.
            TargetGoneError: The bot may not unarchive the thread.
        """
        thread: Thread = await self.refresh(config)
        if thread.locked:
            raise TargetPausedError("thread_locked")
        if not thread.archived:
            return False

        try:
            await thread.edit(archived=False, reason="Global-Chat message")
        except Forbidden as error:
            raise TargetGoneError("forbidden", definitive=False) from error

        self.update(config.guild_id, archived=False, locked=False)
        return True
