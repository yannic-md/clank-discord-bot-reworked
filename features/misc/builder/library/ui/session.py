from dataclasses import dataclass, field
from enum import StrEnum

from discord import Member, Thread
from discord.abc import GuildChannel
from discord.ui import LayoutView

from core.enums.language import SupportedLanguage
from features.misc.builder.library.core.models import TemplateCatalog
from features.misc.builder.library.ui.state import PickerState


class TemplateAction(StrEnum):
    """What can be done on the template screen that asks for something first (and so opens a modal) - or, for an export,
    sends the file at once. The values are the choices of the command."""

    SEARCH = "search"
    NEW_FOLDER = "new_folder"
    IMPORT = "import"
    EXPORT = "export"
    EDIT = "edit"
    DUPLICATE = "duplicate"
    SEND = "send"
    DELETE = "delete"
    RENAME_FOLDER = "rename_folder"
    DELETE_FOLDER = "delete_folder"


COMMAND_ACTIONS: tuple[TemplateAction, ...] = (
    TemplateAction.SEARCH,
    TemplateAction.NEW_FOLDER,
    TemplateAction.IMPORT,
    TemplateAction.EXPORT,
    TemplateAction.EDIT,
    TemplateAction.DUPLICATE,
    TemplateAction.SEND,
    TemplateAction.DELETE,
)
"""The actions the command offers as an argument. The two on a folder are done on the screen, with the folder chosen."""
TEMPLATE_ACTIONS: frozenset[TemplateAction] = frozenset(
    {
        TemplateAction.EXPORT,
        TemplateAction.EDIT,
        TemplateAction.DUPLICATE,
        TemplateAction.SEND,
        TemplateAction.DELETE,
    }
)
"""The actions that are done to the template that is chosen."""
FOLDER_ACTIONS: frozenset[TemplateAction] = frozenset({TemplateAction.RENAME_FOLDER, TemplateAction.DELETE_FOLDER})
"""The actions that are done to the folder that is chosen."""


@dataclass
class LibrarySession:
    """What the template screen of one person knows: who they are, where they are, the templates they can use and what
    they have been shown so far. It lives as long as the screen does."""

    language: SupportedLanguage
    guild_id: int
    slashcmd_author_id: int
    slashcmd_author: Member
    slashcmd_channel: GuildChannel | Thread
    catalog: TemplateCatalog | None = None
    picker: PickerState = field(default_factory=PickerState)
    active_view: LayoutView | None = field(default=None, repr=False)
    """The screen that is shown now - tracked so that the one it replaces stops waiting for its own timeout."""
