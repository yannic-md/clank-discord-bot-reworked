from dataclasses import dataclass, field

from discord import Embed, Member, Message, Thread, User
from discord.abc import GuildChannel
from discord.ui import View

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import InteractiveLibrary
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog
from features.misc.builder.library.ui.state import PickerState
from features.misc.builder.session import HandOver, WebhookSender


@dataclass
class BuilderSession:
    """In-memory, per-invocation state for one `/embed-builder` interaction.

    Lives only on the `EmbedBuilderGUI` view hierarchy for the duration of the
    interaction (view timeout); nothing here is persisted. Saved templates live
    in the database - `catalog` is just a per-interaction cache of them, which
    the screens that touch templates refresh.
    """

    guild_id: int
    slashcmd_author_id: int
    slashcmd_author: Member
    slashcmd_channel: GuildChannel | Thread
    language: SupportedLanguage

    content: str = ""
    embeds: list[Embed] = field(default_factory=lambda: [Embed()])
    active_embed_index: int = 0
    channel: GuildChannel | Thread | None = None
    webhook: WebhookSender = field(default_factory=WebhookSender)
    library: InteractiveLibrary = field(default_factory=InteractiveLibrary)
    """The buttons the user defined; which of them sit where is stored in `button_rows`."""
    button_rows: list[list[int]] = field(default_factory=list)
    """The message's button rows (at most five, of at most five buttons), as library ids."""
    active_item_id: int | None = None
    """The button last selected on the "Buttons & Dropdowns" screen."""
    hand_over: HandOver | None = None
    """Set when the builder hands its message over instead of sending it (see `HandOver`)."""
    edit_mode: bool = False
    target_message: Message | None = None
    active_field: int | None = None
    active_template: LibraryEntry | None = None
    catalog: TemplateCatalog | None = None
    """The templates the invoking user can use (their own and the server's), loaded from the database and refreshed by
    the template screens whenever they open or change the set (see `views/templates.py`)."""
    picker: PickerState = field(default_factory=PickerState)
    """What the template screen has been told to show (filters, page, the chosen template)."""
    action_picker: PickerState = field(default_factory=PickerState)
    """The same for the template picker of a message action of a button or dropdown."""
    active_view: View | None = field(default=None, repr=False)
    """The currently shown screen's view - tracked so switching screens can `stop()` the
    previous one, whose own timeout would otherwise still fire independently later and
    overwrite the message with its now-stale (and no longer displayed) buttons."""

    @property
    def active_embed(self) -> Embed:
        """The embed currently being edited."""
        return self.embeds[self.active_embed_index]

    @property
    def message_content(self) -> str | None:
        """The message text, or `None` if it is empty."""
        return self.content or None

    @property
    def target_channel(self) -> GuildChannel | Thread:
        """The channel a message will be sent to: the explicit override, or the invocation channel."""
        return self.channel or self.slashcmd_channel


def is_own_message(message: Message, bot_user: Member | User | None) -> bool:
    """Whether `message` was written by the bot itself."""
    return bot_user is not None and message.author.id == bot_user.id
