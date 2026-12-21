from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from discord import Interaction
from discord.ui import ChannelSelect, LayoutView, MentionableSelect, RoleSelect, Select, UserSelect, View

from features.misc.builder.interactive.models import MessagePayload

AnyView = View | LayoutView
"""A screen of either builder: a classic view (embed builder) or a layout view (container builder)."""

AnySelect = Select | UserSelect | RoleSelect | MentionableSelect | ChannelSelect
"""Every kind of dropdown discord.py offers."""

BUILDER_VIEW_TIMEOUT: float = 900.0
"""How long (seconds) a builder screen stays interactive without any input."""


@dataclass(frozen=True, slots=True)
class HandOver:
    """Makes a builder hand the message it built over to somebody instead of sending it into a channel.

    The builder then has no webhook and no channel to choose, and no buttons or dropdowns (what is handed over is only read:
    nothing in it can be clicked). The button that would send the message sets it (`label`), and there is a button to leave.
    """

    label: str
    """The text of the button that hands the message over."""
    back_label: str
    """The text of the button that leaves the builder."""
    on_set: Callable[[Interaction, MessagePayload], Awaitable[str | None]]
    """Takes the message. Returns what is wrong with it - the builder shows that and stays open; `None` if it took the
    message (and answered the interaction)."""
    on_back: Callable[[Interaction], Awaitable[None]]
    """Leaves the builder (and answers the interaction)."""


@dataclass
class WebhookSender:
    """Custom sender identity a message can be sent with, via a channel webhook."""

    username: str | None = None
    avatar_url: str | None = None
    webhook_url: str | None = None
    validated_channel_id: int | None = None
    explicit_url: bool = False
    display_name: str | None = None
    """The webhook's own name, captured for status display only - never sent as an
    override, so a URL-only webhook (no explicit `username`) keeps its own identity."""

    @property
    def enabled(self) -> bool:
        """Whether any custom sender identity (name, avatar or webhook) is configured."""
        return self.username is not None or self.avatar_url is not None or self.webhook_url is not None
