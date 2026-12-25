from enum import IntEnum, StrEnum


class MessageType(StrEnum):
    """What a Global-Chat message is. Every type is tracked, so the team can delete any message of the chat."""

    USER = "user"
    SERVER_JOIN = "server_join"
    ANNOUNCEMENT = "announcement"
    EVENT = "event"
    SHOWCASE = "showcase"


class MessageStatus(StrEnum):
    """Where a Global-Chat message is on its way to the connected servers."""

    PENDING = "pending"
    DISTRIBUTED = "distributed"
    DELETED = "deleted"


class DeliveryStatus(StrEnum):
    """What became of the copy of a message for one connected server.

    `QUEUED` only exists while the delivery waits in memory - a copy is stored when it is final.
    """

    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"


class RulesKind(StrEnum):
    """What the rules the Global-Team set are made of: a container (Components V2) or embeds - both built in the builders."""

    CONTAINER = "container"
    EMBED = "embed"


class MessageDesign(StrEnum):
    """How a server gets the messages of the chat (a setting of the server, `/global-chat design`)."""

    CONTAINER = "container"
    """A container of Components V2 (the default)."""
    CONTAINER_COMPACT = "compact"
    """The container with fewer details, for busy chats. (The stored values are 16 characters at most.)"""
    CLASSIC = "classic"
    """The embed design the chat had before the containers."""
    CLASSIC_COMPACT = "classic_compact"
    """The embed with fewer details."""
    PLAIN = "plain"
    """A normal message: plain text under the name and the picture of its author."""
    CUSTOM_CONTAINER = "custom_container"
    """A template the server built with the container builder."""
    CUSTOM_EMBED = "custom_embed"
    """A template the server built with the embed builder."""


class GuildStatus(StrEnum):
    """The state of the Global-Chat of one server."""

    ACTIVE = "active"
    CLOSED = "closed"
    """The admins switched the Global-Chat off for their server (`/global-chat close`)."""
    BROKEN = "broken"
    """The channel or the webhook is gone: nothing is sent to the server until its admins run the setup again."""


class QueuePriority(IntEnum):
    """What the delivery queue handles first (a smaller number comes first), see `PRIORITY_DELAY_SECONDS`."""

    MODERATION_DELETE = 1
    ANNOUNCEMENT_HIGH = 2
    USER_MESSAGE = 3
    SERVER_JOIN = 4
    OWN_EDIT_DELETE = 5
    ANNOUNCEMENT_MEDIUM = 6
    ANNOUNCEMENT_LOW = 7
    EVENT = 8
    SHOWCASE = 9
