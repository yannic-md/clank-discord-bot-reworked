import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from discord.ui import TextDisplay

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.engine import DeliveryQueue, QueueSettings
from features.global_chat.delivery.jobs import DeliveryJob
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.message_flow.message_actions import ActionStatus, MessageActions
from features.global_chat.message_flow.pipeline import MessagePipeline
from features.global_chat.message_flow.rebuild import Rebuilder
from features.global_chat.safety.cooldown import MessageCooldowns
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock, ScriptedSender, settle
from tests.global_chat.runtime_support import connect, make_runtime

CUSTOM = MessageDesign.CUSTOM_EMBED  # (which of the two is stored says nothing: the template of the language decides)


def shown_text(payload: object) -> str:
    """Every text of a message that is sent."""
    assert isinstance(payload, OutgoingMessage)
    texts: list[str] = [payload.content or ""]
    for embed in payload.embeds:
        texts.extend((embed.author.name or "", embed.title or "", embed.description or "", embed.footer.text or ""))
        texts.extend(f"{field.name}\n{field.value}" for field in embed.fields)
    if payload.view is not None:
        texts.extend(item.content for item in payload.view.walk_children() if isinstance(item, TextDisplay))
    return "\n".join(texts)


class World:
    """A Global-Chat with the parts a message passes on its way; the database is not there, what was stored stays in the
    buffer of the message store. Server 1 is the one the messages are written on."""

    # noinspection PyProtectedMember
    def __init__(self, *, workers: int = QueueSettings().workers) -> None:
        self.clock = ManualClock()
        self.sender = ScriptedSender()
        self.runtime = make_runtime()
        self.runtime.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, None)
        self.runtime.avatars.picture_of = AsyncMock(return_value=None)
        self.queue = DeliveryQueue(
            self.sender,
            settings=QueueSettings(workers=workers),
            on_result=self.runtime._store_result,
            clock=self.clock,
            call_later=self.clock.call_later,
        )
        self.runtime.queue = self.queue
        self.client = MagicMock()
        self.client.user = SimpleNamespace(id=4242, name="Clank")
        avatar = SimpleNamespace(url="https://cdn/alice.png")
        avatar.replace = lambda **_: avatar
        self.client.get_user.return_value = SimpleNamespace(id=5, name="alice", global_name="Alice", display_avatar=avatar)
        store, registry = self.runtime.store, self.runtime.registry
        preferences = self.runtime.preferences
        self.pipeline = MessagePipeline(
            self.client,
            registry,
            self.runtime.stats,
            store,
            self.queue,
            preferences=preferences,
            experience=self.runtime.experience,
            cooldowns=MessageCooldowns(0.0, 0.0, self.clock),
            clock=self.clock,
        )
        rebuilder = Rebuilder(
            self.client, registry, self.runtime.stats, preferences=preferences, experience=self.runtime.experience
        )
        self.actions = MessageActions(registry, store, self.queue, rebuilder)
        self.actions.taken_down_listeners.append(self.runtime.experience.revoke)  # (wired as in the runtime)
        self.runtime.pipeline, self.runtime.actions = self.pipeline, self.actions
        self.sent: int = 0
        self.queue.start()

    def server(
        self,
        guild_id: int,
        language: SupportedLanguage,
        design: MessageDesign = CUSTOM,
        **templates: CustomTemplate,
    ) -> None:
        """Connect a server; `templates` are those of its own design by language (`de=...`, `en=...`)."""
        connect(self.runtime, guild_id, guild_id * 10, language=language, design=design)
        for code, template in templates.items():
            self.runtime.registry.set_custom_design(guild_id, SupportedLanguage(code), template)
        if templates:  # (a stored template switches to the own design: a test may want a server to have another one since)
            self.runtime.registry.set_design(guild_id, design)

    async def say(self, content: str = "hello world", **message: Any) -> dict[int, DeliveryJob]:
        """A user writes on server 1 (`message` is handed to `make_message`); returns what every server was sent, by
        server."""
        self.sent += 1
        before = len(self.sender.delivered)
        task = asyncio.create_task(self.pipeline.handle(make_message(message_id=self.sent, content=content, **message)))
        await settle()
        await asyncio.wait_for(task, 1)
        return {job.guild_id: job for job in self.sender.delivered[before:]}

    def last_message_id(self) -> int:
        return self.sender.delivered[-1].message_id

    async def change(self, action: str, *arguments: object) -> dict[int, DeliveryJob]:
        """The author edits or deletes their last message; returns what every server is told."""
        message_id = self.last_message_id()
        before = len(self.sender.delivered)
        result = await getattr(self.actions, action)(5, message_id, *arguments)
        assert result.status is ActionStatus.DONE, result
        await settle()
        return {job.guild_id: job for job in self.sender.delivered[before:]}
