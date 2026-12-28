from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from core.db.repositories.global_chat.guild_repository import GuildRecord, list_guilds
from core.db.repositories.language.guild_language_repository import list_guild_languages
from core.enums.global_chat import GuildStatus, MessageDesign
from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from features.global_chat.common.custom_template import DESIGN_OF_KIND, CustomTemplate, templates_from_data


@dataclass(frozen=True, slots=True)
class GuildConfig:
    """What the message path needs to know about a connected server - kept in memory, so no message waits for the database.

    The webhook token is a secret: it is not part of the `repr`, never logged, and only given to `Webhook` objects.
    """

    guild_id: int
    channel_id: int
    webhook_id: int
    webhook_token: str = field(repr=False)
    invite_code: str | None
    status: GuildStatus
    language: SupportedLanguage
    joined_at: datetime
    parent_channel_id: int | None = None
    """The channel a thread belongs to - set if the chat runs in a thread (`channel_id` is the thread then)."""
    thread_locked: bool = False
    """The thread is locked: nothing is sent into it until it is unlocked."""
    topic_template: str | None = None
    """The description of the chat channel as the server wrote it (`{user}` and `{server}` stand for the counters) -
    `None` while the server uses the one the bot writes."""
    closed_until: datetime | None = None
    """While the chat is closed: when it opens again by itself (UTC, as stored) - `None` for "until the admins open it"."""
    closed_reason: str | None = None
    """While the chat is closed: why the admins closed it."""
    closed_message_id: int | None = None
    """While the chat is closed: the pinned message in its channel that says so."""
    design: MessageDesign = MessageDesign.CONTAINER
    """How the messages of the chat look on this server (`/global-chat-setup`)."""
    customs: Mapping[SupportedLanguage, CustomTemplate] = field(default_factory=dict, hash=False)
    """The templates of the server's own design, one for every language it has built one for."""
    description: str | None = None
    """What the server says about itself: `None` while its admins never touched it (what Discord says stands in then),
    empty once they deleted it (see `server_profile`)."""
    invite_public: bool | None = None
    """What the admins chose about the invite of the server, `None` while they did not (see `server_profile`)."""
    webhook_name: str | None = None
    """The name the server gave the webhook of its chat, `None` for that of the bot."""

    @property
    def custom(self) -> CustomTemplate | None:
        """The template for the language of the server, `None` while it has built none for it."""
        return self.customs.get(self.language)

    @property
    def shown_design(self) -> MessageDesign:
        """The design the messages of the server are made in. With a design of its own that is the one of the template for
        its language - the container design while it has none for it."""
        if self.design not in DESIGN_OF_KIND.values():
            return self.design
        custom: CustomTemplate | None = self.custom
        return custom.design if custom is not None else MessageDesign.CONTAINER

    @property
    def is_active(self) -> bool:
        """Whether messages are accepted from the server."""
        return self.status is GuildStatus.ACTIVE

    @property
    def receives(self) -> bool:
        """Whether messages are sent to the server: it is active, and its thread (if it has one) is not locked."""
        return self.is_active and not self.thread_locked

    @property
    def thread_id(self) -> int | None:
        """The thread the chat runs in, if it runs in one."""
        return self.channel_id if self.parent_channel_id is not None else None

    @property
    def stored_invite_url(self) -> str | None:
        """The permanent invite of the server, also of one that hides it. What the other servers may see of it is
        `server_profile.shown_invite`."""
        return f"https://discord.gg/{self.invite_code}" if self.invite_code else None


def _config(record: GuildRecord, language: SupportedLanguage) -> GuildConfig:
    return GuildConfig(
        record.guild_id,
        record.channel_id,
        record.webhook_id,
        record.webhook_token,
        record.invite_code,
        record.status,
        language,
        record.joined_at,
        record.parent_channel_id,
        topic_template=record.topic_template,
        closed_until=record.closed_until,
        closed_reason=record.closed_reason,
        closed_message_id=record.closed_message_id,
        design=record.design,
        customs=templates_from_data(record.custom_template),
        description=record.description,
        invite_public=record.invite_public,
        webhook_name=record.webhook_name,
    )


class GuildRegistry:
    """All servers that are connected to the Global-Chat, in memory.

    Looked up for every message (by the channel it was written in) and for every delivery (the servers that receive it),
    changed by the setup commands and the self-healing of the queue.
    """

    def __init__(self) -> None:
        """Start without any server (see `load`)."""
        self._guilds: dict[int, GuildConfig] = {}
        self._by_channel: dict[int, int] = {}
        self._by_parent: dict[int, int] = {}
        self._active: tuple[GuildConfig, ...] | None = None

    async def load(self) -> None:
        """Replace the content with what the database knows: the servers and the language of every one of them."""
        records: list[GuildRecord] = await list_guilds()
        languages: dict[int, SupportedLanguage] = await list_guild_languages([record.guild_id for record in records])

        self._guilds = {
            record.guild_id: _config(record, languages.get(record.guild_id, DEFAULT_LANGUAGE)) for record in records
        }
        self._by_channel = {config.channel_id: config.guild_id for config in self._guilds.values()}
        self._by_parent = {
            parent_id: config.guild_id
            for config in self._guilds.values()
            if (parent_id := config.parent_channel_id) is not None
        }
        self._active = None

    def __len__(self) -> int:
        """How many servers are connected (in any state)."""
        return len(self._guilds)

    def get(self, guild_id: int) -> GuildConfig | None:
        """The Global-Chat of a server, if it is connected."""
        return self._guilds.get(guild_id)

    def for_channel(self, channel_id: int) -> GuildConfig | None:
        """The server whose Global-Chat channel this is."""
        guild_id: int | None = self._by_channel.get(channel_id)
        return self._guilds.get(guild_id) if guild_id is not None else None

    def for_parent(self, channel_id: int) -> GuildConfig | None:
        """The server whose Global-Chat runs in a thread of this channel (the webhook of the chat belongs to the channel)."""
        guild_id: int | None = self._by_parent.get(channel_id)
        return self._guilds.get(guild_id) if guild_id is not None else None

    def all(self) -> tuple[GuildConfig, ...]:
        """Every connected server, whatever its state."""
        return tuple(self._guilds.values())

    def active(self) -> tuple[GuildConfig, ...]:
        """The servers that receive messages: active ones, except those whose thread is locked (the order is not defined)."""
        cached: tuple[GuildConfig, ...] | None = self._active
        if cached is not None:
            return cached

        active: tuple[GuildConfig, ...] = tuple(config for config in self._guilds.values() if config.receives)
        self._active = active
        return active

    def put(self, record: GuildRecord, language: SupportedLanguage) -> GuildConfig:
        """Add a server, or replace its configuration (the chat was set up or moved)."""
        previous: GuildConfig | None = self._guilds.get(record.guild_id)
        if previous is not None:
            self._unindex(previous)

        config: GuildConfig = _config(record, language)
        self._guilds[config.guild_id] = config
        self._by_channel[config.channel_id] = config.guild_id
        parent_id: int | None = config.parent_channel_id
        if parent_id is not None:
            self._by_parent[parent_id] = config.guild_id
        self._active = None
        return config

    def remove(self, guild_id: int) -> GuildConfig | None:
        """Drop a server that left the Global-Chat; returns what it had, or `None` if it was not connected."""
        config: GuildConfig | None = self._guilds.pop(guild_id, None)
        if config is not None:
            self._unindex(config)
            self._active = None
        return config

    def _unindex(self, config: GuildConfig) -> None:
        """Forget the channels a server was found by."""
        self._by_channel.pop(config.channel_id, None)
        parent_id: int | None = config.parent_channel_id
        if parent_id is not None:
            self._by_parent.pop(parent_id, None)

    def set_status(
        self,
        guild_id: int,
        status: GuildStatus,
        *,
        closed_until: datetime | None = None,
        closed_reason: str | None = None,
        closed_message_id: int | None = None,
    ) -> GuildConfig | None:
        """Change the state of a connected server; `None` if it is not connected. When it opens again by itself, why it
        was closed and the message that says so are only kept for a closed one."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        closed: bool = status is GuildStatus.CLOSED
        changed: GuildConfig = replace(
            config,
            status=status,
            closed_until=closed_until if closed else None,
            closed_reason=closed_reason if closed else None,
            closed_message_id=closed_message_id if closed else None,
        )
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_thread_locked(self, guild_id: int, locked: bool) -> GuildConfig | None:
        """The thread of a server was locked or unlocked: a locked one is not sent to; `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, thread_locked=locked)
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_invite(self, guild_id: int, invite_code: str | None) -> GuildConfig | None:
        """Change the invite of a connected server; `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, invite_code=invite_code)
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_description(self, guild_id: int, description: str | None) -> GuildConfig | None:
        """The server wrote what it is about (or took it back); `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None
        return self._replaced(replace(config, description=description))

    def set_invite_public(self, guild_id: int, public: bool) -> GuildConfig | None:
        """The admins chose whether the other servers get the invite; `None` if the server is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None
        return self._replaced(replace(config, invite_public=public))

    def set_webhook_name(self, guild_id: int, name: str | None) -> GuildConfig | None:
        """The server renamed the webhook of its chat; `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None
        return self._replaced(replace(config, webhook_name=name))

    def _replaced(self, changed: GuildConfig) -> GuildConfig:
        self._guilds[changed.guild_id] = changed
        self._active = None
        return changed

    def set_closed_message(self, guild_id: int, message_id: int | None) -> GuildConfig | None:
        """The pinned message that says the chat is closed (or none any more); `None` if the server is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, closed_message_id=message_id)
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_topic_template(self, guild_id: int, template: str | None) -> GuildConfig | None:
        """The server wrote its own description (or went back to the bot's); `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, topic_template=template)
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_design(self, guild_id: int, design: MessageDesign) -> GuildConfig | None:
        """The server chose another design; `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, design=design)
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_custom_design(self, guild_id: int, language: SupportedLanguage, custom: CustomTemplate) -> GuildConfig | None:
        """The server built a design of its own for `language` and uses its own design; `None` if it is not connected."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is None:
            return None

        changed: GuildConfig = replace(config, design=custom.design, customs={**config.customs, language: custom})
        self._guilds[guild_id] = changed
        self._active = None
        return changed

    def set_language(self, guild_id: int, language: SupportedLanguage) -> None:
        """The server changed its language (a server that is not connected does not matter)."""
        config: GuildConfig | None = self._guilds.get(guild_id)
        if config is not None:
            self._guilds[guild_id] = replace(config, language=language)
            self._active = None
