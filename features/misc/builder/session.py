from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

from discord import Embed, File, Interaction
from discord.ui import ChannelSelect, Item, LayoutView, MentionableSelect, RoleSelect, Select, UserSelect, View

from features.misc.builder.interactive.models import MessagePayload

AnyView = View | LayoutView
"""A screen of either builder: a classic view (embed builder) or a layout view (container builder)."""

AnySelect = Select | UserSelect | RoleSelect | MentionableSelect | ChannelSelect
"""Every kind of dropdown discord.py offers."""

BUILDER_VIEW_TIMEOUT: float = 900.0
"""How long (seconds) a builder screen stays interactive without any input."""


@dataclass(frozen=True, slots=True)
class Sample:
    """The message being built as it would arrive: with sample data in place of its placeholders."""

    content: str = ""
    embeds: Sequence[Embed] = ()
    items: Sequence[Item] = ()
    """The components of a message of the container builder."""
    files: Sequence[File] = ()
    """What the message shows that has to be uploaded with it."""


@dataclass(frozen=True, slots=True)
class PlaceholderTools:
    """What a builder offers on top if what it hands over has placeholders: a button that switches sample data in their
    place on and off (only what is shown changes, never what was built) and one that lists them."""

    off_label: str
    """The text of the switch while the placeholders are shown."""
    on_label: str
    """The text of the switch while the sample data is shown."""
    sample: Callable[[Interaction, MessagePayload], Awaitable[Sample | str]]
    """The message with sample data - or why it cannot be shown. The interaction is deferred already."""
    too_large: str
    """What to tell if the sample has no room beside the controls of the builder."""
    variables_label: str
    variables: Callable[[Interaction, MessagePayload], Awaitable[None]]
    """Answers the interaction with the placeholders there are and what the message is missing."""
    complete: Callable[[MessagePayload], bool]
    """Whether the message shows every placeholder it has to - its button says so."""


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
    stand_ins: Mapping[str, str] = field(default_factory=dict)
    """What may be typed where a picture is asked for (a placeholder such as `{user.avatar}`), and the address of the
    picture that stands in for it - whoever takes the message knows what that address means."""
    placeholders: PlaceholderTools | None = None
    """What the builder offers for a message with placeholders; `None` for one without."""


def with_stand_ins(hand_over: HandOver | None, links: str) -> str:
    """The text of a field for links (one link per line) with the placeholders a builder takes replaced by the pictures
    that stand in for them."""
    if hand_over is None:
        return links
    return "\n".join(hand_over.stand_ins.get(line.strip(), line) for line in links.splitlines())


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
