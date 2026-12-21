from dataclasses import dataclass, field

from discord import Member, Message, Thread
from discord.abc import GuildChannel
from discord.ui import LayoutView

from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.translations import t
from features.misc.builder.interactive.draft import InteractiveLibrary
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog
from features.misc.builder.library.ui.state import PickerState
from features.misc.builder.session import HandOver, WebhookSender


@dataclass
class ContainerBuilderSession:
    """In-memory, per-invocation state for one `/container-builder` interaction.

    Lives only on the current screen's view hierarchy for the duration of the interaction
    (view timeout); nothing here is persisted.
    """

    guild_id: int
    slashcmd_author_id: int
    slashcmd_author: Member
    slashcmd_channel: GuildChannel | Thread
    language: SupportedLanguage

    components: list[ComponentNode] = field(default_factory=list)
    next_id: int = 1
    webhook: WebhookSender = field(default_factory=WebhookSender)
    library: InteractiveLibrary = field(default_factory=InteractiveLibrary)
    """The buttons the user defined; which of them sit where in the message is stored in `components`."""
    active_item_id: int | None = None
    """The button last selected on the "Buttons & Dropdowns" screen."""
    catalog: TemplateCatalog | None = None
    """The templates the invoking user can use (their own and the server's), loaded from the database and refreshed by
    the template screen whenever it opens or changes the set."""
    picker: PickerState = field(default_factory=PickerState)
    """What the template screen has been told to show (filters, page, the chosen template)."""
    action_picker: PickerState = field(default_factory=PickerState)
    """The same for the template picker of a message action of a button or dropdown."""
    active_template: LibraryEntry | None = None
    """The template loaded last (or saved from the builder): saving under its name replaces it."""
    hand_over: HandOver | None = None
    """Set when the builder hands its message over instead of sending it (see `HandOver`)."""
    edit_mode: bool = False
    target_message: Message | None = None
    """Set (together with `edit_mode`) when one of the bot's own messages is being edited in place;
    otherwise a loaded message is only a copy and gets sent as a new message."""
    channel: GuildChannel | Thread | None = None
    active_view: LayoutView | None = field(default=None, repr=False)
    """The currently shown screen's view - tracked so switching screens can `stop()` the
    previous one, whose own timeout would otherwise still fire independently later and
    overwrite the message with its now-stale (and no longer displayed) buttons."""

    active_selection: dict[tuple[int | None, ComponentKind | None], int] = field(default_factory=dict)
    """Remembers, per (parent container id or None, kind - or None for the order screen),
    which component id was last selected there, so switching screens and coming back
    doesn't reset the selection back to the first item every time."""

    @property
    def target_channel(self) -> GuildChannel | Thread:
        """The channel the message will be sent to: the explicit override, or the invocation channel."""
        return self.channel or self.slashcmd_channel

    def remember_selection(self, key: tuple[int | None, ComponentKind | None], nodes: list[ComponentNode]) -> int | None:
        """The id of the component selected for `key`: the one selected there before, as long as it is still among
        `nodes`, otherwise the first of them. It is remembered for the next time; `None` if there is no component."""
        active_id = self.active_selection.get(key)
        if active_id is not None and not any(node.id == active_id for node in nodes):
            active_id = None
        if active_id is None and nodes:
            active_id = nodes[0].id
        if active_id is not None:
            self.active_selection[key] = active_id
        else:
            self.active_selection.pop(key, None)
        return active_id

    def new_id(self) -> int:
        """Hand out the next unused component id."""
        node_id = self.next_id
        self.next_id += 1
        return node_id

    def __post_init__(self) -> None:
        """Seed a new session with one default text display."""
        # A fresh `/container-builder` invocation always starts with one seeded TextDisplay,
        # so the main screen's live preview is never blank on first use.
        if not self.components:
            self.components.append(
                ComponentNode(
                    id=self.new_id(), kind=ComponentKind.TEXT_DISPLAY, content=t(self.language, "main.default_content")
                )
            )
