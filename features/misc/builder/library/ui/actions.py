from discord import Interaction
from discord.ui import Modal

from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import Folder, LibraryEntry
from features.misc.builder.library.operations import transfer, usage
from features.misc.builder.library.ui.dialogs.modals import (
    After,
    DeleteFolderModal,
    DeleteModal,
    DuplicateModal,
    EditModal,
    ImportModal,
    NewFolderModal,
    RenameFolderModal,
    SendModal,
)
from features.misc.builder.library.ui.picker import SearchModal
from features.misc.builder.library.ui.session import FOLDER_ACTIONS, TEMPLATE_ACTIONS, LibrarySession, TemplateAction
from features.misc.builder.library.ui.template_screens import requester_of, usage_warning


def chosen_folder(session: LibrarySession) -> Folder | None:
    """The folder the screen is narrowed down to - `None` while it shows the templates of all of them (or a built-in one)."""
    folder = session.picker.folder
    return session.catalog.folder(folder) if session.catalog is not None and isinstance(folder, int) else None


async def delete_warning(session: LibrarySession, entry: LibraryEntry) -> str:
    """What to tell somebody who is about to delete a template about the places that still use it (nothing, if none do)."""
    places = await usage.usages_of(entry.key, session.language)
    return usage_warning(session.language, entry, places) if places else ""


async def open_action(
    session: LibrarySession,
    interaction: Interaction,
    action: TemplateAction,
    entry: LibraryEntry | None,
    after: After,
) -> None:
    """Ask what the action needs to know, in a modal. An action on a template needs one that is chosen - an action on a
    folder, a folder - and says so instead if there is none. `after` shows the screen once the modal is done."""
    language = session.language
    folder = chosen_folder(session)
    if (action in TEMPLATE_ACTIONS and entry is None) or (action in FOLDER_ACTIONS and folder is None):
        key = "picker.nothing_chosen" if action in TEMPLATE_ACTIONS else "picker.no_folder"
        await after(interaction, None, lt(language, key))
        return

    if action is TemplateAction.EXPORT:
        assert entry is not None
        problem = await transfer.send_export(interaction, language, requester_of(session), entry)
        if problem is not None:
            await after(interaction, None, error_text(language, problem))
        return

    modal: Modal
    if action is TemplateAction.SEARCH:

        async def refresh(refreshed: Interaction) -> None:
            """Show the screen again, narrowed down by the search."""
            await after(refreshed, None, None)

        modal = SearchModal(language, session.picker, refresh)
    elif action is TemplateAction.NEW_FOLDER:
        modal = NewFolderModal(session, after)
    elif action is TemplateAction.IMPORT:
        modal = ImportModal(session, after)
    elif action in FOLDER_ACTIONS:
        assert folder is not None
        modal = (
            RenameFolderModal(session, after, folder)
            if action is TemplateAction.RENAME_FOLDER
            else DeleteFolderModal(session, after, folder)
        )
    else:
        assert entry is not None
        if action is TemplateAction.EDIT:
            modal = EditModal(session, after, entry)
        elif action is TemplateAction.DUPLICATE:
            modal = DuplicateModal(session, after, entry)
        elif action is TemplateAction.SEND:
            modal = SendModal(session, after, entry)
        else:
            modal = DeleteModal(session, after, entry, await delete_warning(session, entry))
    await interaction.response.send_modal(modal)
