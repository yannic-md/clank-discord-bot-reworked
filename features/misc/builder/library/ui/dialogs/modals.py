from collections.abc import Awaitable, Callable
from typing import Protocol

from discord import HTTPException, Interaction, SelectDefaultValue, SelectDefaultValueType, SelectOption
from discord.abc import Messageable
from discord.ui import ChannelSelect, FileUpload, Label, Modal, Select, TextDisplay, TextInput

from core.discord_api.limits import MAX_FOLDER_NAME_LENGTH, MAX_IMPORT_BYTES
from features.misc.builder.channels import TARGET_CHANNEL_TYPES, resolve_selected_channel
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters, service
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import Folder, LibraryEntry, LibraryError, TemplateScope
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.operations import sending, transfer
from features.misc.builder.library.ui.session import LibrarySession
from features.misc.builder.library.ui.template_screens import CatalogSession, requester_of
from features.misc.builder.templates import DEFAULT_FOLDER_EMOJI, MAX_TEMPLATE_NAME_LENGTH
from features.misc.builder.validation import convert_to_emoji


class After(Protocol):
    """What a modal calls when it is done: it shows the template screen again - or, before it replaces a template, asks."""

    async def __call__(self, interaction: Interaction, notice: str | None, error: str | None, /) -> None:
        """Show the screen again: the interaction, a text for what was done and a text for what went wrong."""

    async def ask(
        self, interaction: Interaction, name: str, replace: Callable[[Interaction, After], Awaitable[None]], /
    ) -> None:
        """Ask whether the template `name` is to be replaced. `replace` runs if it is - with the interaction of the
        answer and the `After` to show the screen with; if it is not, the screen is shown as it was."""


UNSORTED_VALUE: str = "none"
"""The value of the option of the folder dropdown that stands for no folder."""


def _scope_select(session: CatalogSession, current: TemplateScope) -> Select:
    """The dropdown that asks whose template (or folder) it is - made for those who may change the server's."""
    language = session.language
    return Select(
        options=[
            SelectOption(
                label=lt(language, f"scope.{scope.value}"),
                description=lt(language, f"save.scope.{scope.value}"),
                value=scope.value,
                emoji="🏠" if scope is TemplateScope.SERVER else "👤",
                default=scope is current,
            )
            for scope in TemplateScope
        ]
    )


def _chosen_scope(select: Select | None) -> TemplateScope:
    """The owner a scope dropdown says - the user's own, if there was none to ask."""
    return TemplateScope(select.values[0]) if select is not None and select.values else TemplateScope.PERSONAL


class _CatalogModal(Modal):
    """What the modals that work in a builder as well as on the template screen have in common: who asks (and which
    templates they can use), and what happens when they are done."""

    def __init__(self, session: CatalogSession, after: After, *, title_key: str) -> None:
        """`title_key` names the title of the modal in the locale of the library."""
        super().__init__(title=lt(session.language, title_key))
        self.session = session
        self.language = session.language
        self.after = after
        self.requester: Requester = requester_of(session)

    async def finish(self, interaction: Interaction, problem: LibraryError | None, done: str) -> None:
        """Show the screen again, with `done` - or the reason `problem` stands for."""
        if problem is not None:
            await self.after(interaction, None, error_text(self.language, problem))
            return
        await self.after(interaction, done, None)


class _LibraryModal(_CatalogModal):
    """What the modals that belong to the template screen of the library alone have in common: they know that screen."""

    session: LibrarySession

    def __init__(self, session: LibrarySession, after: After, *, title_key: str) -> None:
        """`title_key` names the title of the modal in the locale of the library."""
        super().__init__(session, after, title_key=title_key)


class DuplicateModal(_LibraryModal):
    """Asks for the name of the copy of a template - and, for those who manage the server, whose it is."""

    def __init__(self, session: LibrarySession, after: After, entry: LibraryEntry) -> None:
        """`entry` is the template to copy."""
        super().__init__(session, after, title_key="modals.duplicate.title")
        self.entry = entry
        suffix = lt(self.language, "done.copy_suffix")
        self.name_input: TextInput = TextInput(
            min_length=1,
            max_length=MAX_TEMPLATE_NAME_LENGTH,
            default=f"{entry.name[: MAX_TEMPLATE_NAME_LENGTH - 20]} ({suffix})",
        )
        self.add_item(Label(text=lt(self.language, "modals.name.question"), component=self.name_input))
        self.scope_select: Select | None = None
        if self.requester.manages_server:
            scope_select = _scope_select(session, entry.scope)  # (a variable: an attribute is no sure `Select` to a checker)
            self.scope_select = scope_select
            self.add_item(Label(text=lt(self.language, "save.scope.question"), component=scope_select))

    async def on_submit(self, interaction: Interaction) -> None:
        """Copy the template."""
        scope = _chosen_scope(self.scope_select) if self.scope_select is not None else None
        copied = await service.duplicate_template(self.requester, self.entry.key, scope=scope, name=self.name_input.value)
        problem = copied if isinstance(copied, LibraryError) else None
        await self.finish(interaction, problem, lt(self.language, "done.duplicated", name=self.entry.name))


class EditModal(_LibraryModal):
    """Asks for what a template is called and which folder it is in."""

    def __init__(self, session: LibrarySession, after: After, entry: LibraryEntry) -> None:
        """`entry` is the template to change; it can go into the folders of its own owner."""
        super().__init__(session, after, title_key="modals.edit.title")
        self.entry = entry
        self.name_input: TextInput = TextInput(min_length=1, max_length=MAX_TEMPLATE_NAME_LENGTH, default=entry.name)
        self.add_item(Label(text=lt(self.language, "modals.name.question"), component=self.name_input))

        self.folder_select: Select | None = None
        folders = [folder for folder in (session.catalog.folders if session.catalog else []) if folder.scope is entry.scope]
        if folders:
            options = [
                SelectOption(
                    label=lt(self.language, "folders.none"),
                    value=UNSORTED_VALUE,
                    emoji="📥",
                    default=entry.folder_id is None,
                ),
                *(
                    SelectOption(
                        label=folder.name[:100],
                        value=str(folder.id),
                        emoji=folder.emoji,
                        default=entry.folder_id == folder.id,
                    )
                    for folder in folders
                ),
            ]
            folder_select: Select = Select(options=options)
            self.folder_select = folder_select
            self.add_item(Label(text=lt(self.language, "save.folder.question"), component=folder_select))

    async def on_submit(self, interaction: Interaction) -> None:
        """Change what is different: the name and the folder - nothing is changed if the name is refused."""
        key, name = self.entry.key, self.name_input.value.strip()
        problem: LibraryError | None = None

        if name != self.entry.name:
            problem = await service.rename_template(self.requester, key, name)
        if problem is None and self.folder_select is not None and self.folder_select.values:
            chosen = self.folder_select.values[0]
            folder_id = int(chosen) if chosen.isdecimal() else None
            if folder_id != self.entry.folder_id:
                problem = await service.move_template(self.requester, key, folder_id)
        await self.finish(interaction, problem, lt(self.language, "done.updated", name=name))


class SendModal(_LibraryModal):
    """Asks where to send a template - the channel the screen was opened in, to begin with - and sends it."""

    def __init__(self, session: LibrarySession, after: After, entry: LibraryEntry) -> None:
        """`entry` is the template to send."""
        super().__init__(session, after, title_key="modals.send.title")
        self.entry = entry
        channel = session.slashcmd_channel
        self.add_item(TextDisplay(lt(self.language, "modals.send.ask", name=entry.name)))
        self.channel_select: ChannelSelect = ChannelSelect(
            channel_types=TARGET_CHANNEL_TYPES,
            default_values=[SelectDefaultValue(id=channel.id, type=SelectDefaultValueType.channel)],
        )
        self.add_item(Label(text=lt(self.language, "modals.send.channel"), component=self.channel_select))

    async def on_submit(self, interaction: Interaction) -> None:
        """Send the template - if the member may write in that channel."""
        language = self.language
        channel = await resolve_selected_channel(self.channel_select.values[0])
        record = await service.load_record(self.requester, self.entry.key)
        if isinstance(record, LibraryError):
            await self.finish(interaction, record, "")
            return

        member = self.session.slashcmd_author
        problem = sending.unsendable(language, record, channel, member)
        if problem is None and not isinstance(channel, sending.SendableChannel):
            problem = lt(language, "send.no_access", channel=channel.mention)
        if problem is not None:
            await self.after(interaction, None, problem)
            return

        assert isinstance(channel, Messageable) and isinstance(channel, sending.SendableChannel)
        sent = await sending.send_template(language, record, channel)
        if isinstance(sent, str):
            await self.after(interaction, None, sent)
            return

        await service.mark_used(self.requester, self.entry.key)
        done = lt(language, "send.done", name=self.entry.name, channel=channel.mention, jump_url=sent.jump_url)
        await self.after(interaction, done, None)


class DeleteModal(_LibraryModal):
    """Asks whether to delete a template - and, if it is still used somewhere, says where."""

    def __init__(self, session: LibrarySession, after: After, entry: LibraryEntry, warning: str) -> None:
        """`entry` is the template to delete and `warning` what to tell about the places that use it (maybe nothing)."""
        super().__init__(session, after, title_key="modals.delete.title")
        self.entry = entry
        self.add_item(
            TextDisplay("\n\n".join(part for part in (lt(self.language, "delete.ask", name=entry.name), warning) if part))
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Delete the template."""
        problem = await service.delete_template(self.requester, self.entry.key)
        if self.session.picker.selected == self.entry.key:
            self.session.picker.selected = None
        await self.finish(interaction, problem, lt(self.language, "done.deleted", name=self.entry.name))


class NewFolderModal(_LibraryModal):
    """Asks for the name and the emoji of a new folder - and, for those who manage the server, whose it is."""

    def __init__(self, session: LibrarySession, after: After) -> None:
        """Create the modal."""
        super().__init__(session, after, title_key="modals.folder_new.title")
        self.name_input: TextInput = TextInput(
            placeholder=lt(self.language, "modals.folder.name.placeholder"), min_length=1, max_length=MAX_FOLDER_NAME_LENGTH
        )
        self.emoji_input: TextInput = TextInput(
            placeholder=lt(self.language, "modals.folder.emoji.placeholder"), required=False, max_length=100
        )
        self.add_item(Label(text=lt(self.language, "modals.name.question"), component=self.name_input))
        self.add_item(Label(text=lt(self.language, "modals.folder.emoji.question"), component=self.emoji_input))
        self.scope_select: Select | None = None
        if self.requester.manages_server:
            scope_select = _scope_select(session, TemplateScope.PERSONAL)
            self.scope_select = scope_select
            self.add_item(Label(text=lt(self.language, "save.scope.question"), component=scope_select))

    async def on_submit(self, interaction: Interaction) -> None:
        """Create the folder."""
        guild = interaction.guild
        assert guild is not None
        emoji = self.emoji_input.value.strip()
        icon = convert_to_emoji(emoji, guild) if emoji else DEFAULT_FOLDER_EMOJI
        if icon is None:
            await self.after(interaction, None, lt(self.language, "errors.invalid_emoji"))
            return

        name = self.name_input.value.strip()
        created = await service.create_folder(self.requester, _chosen_scope(self.scope_select), name, icon)
        problem = created if isinstance(created, LibraryError) else None
        await self.finish(interaction, problem, lt(self.language, "done.folder_created", name=name))


class RenameFolderModal(_LibraryModal):
    """Asks for the new name and emoji of a folder."""

    def __init__(self, session: LibrarySession, after: After, folder: Folder) -> None:
        """`folder` is the folder to change."""
        super().__init__(session, after, title_key="modals.folder_rename.title")
        self.folder = folder
        self.name_input: TextInput = TextInput(min_length=1, max_length=MAX_FOLDER_NAME_LENGTH, default=folder.name)
        self.emoji_input: TextInput = TextInput(
            placeholder=lt(self.language, "modals.folder.emoji.placeholder"),
            required=False,
            max_length=100,
            default=folder.emoji,
        )
        self.add_item(Label(text=lt(self.language, "modals.name.question"), component=self.name_input))
        self.add_item(Label(text=lt(self.language, "modals.folder.emoji.question"), component=self.emoji_input))

    async def on_submit(self, interaction: Interaction) -> None:
        """Rename the folder."""
        guild = interaction.guild
        assert guild is not None
        emoji = self.emoji_input.value.strip()
        icon = convert_to_emoji(emoji, guild) if emoji else self.folder.emoji
        if icon is None:
            await self.after(interaction, None, lt(self.language, "errors.invalid_emoji"))
            return

        name = self.name_input.value.strip()
        problem = await service.rename_folder(self.requester, self.folder.id, name, icon)
        await self.finish(interaction, problem, lt(self.language, "done.folder_renamed", name=name))


class DeleteFolderModal(_LibraryModal):
    """Asks whether to delete a folder (its templates stay, unsorted)."""

    def __init__(self, session: LibrarySession, after: After, folder: Folder) -> None:
        """`folder` is the folder to delete."""
        super().__init__(session, after, title_key="modals.folder_delete.title")
        self.folder = folder
        self.add_item(TextDisplay(lt(self.language, "modals.folder_delete.ask", name=folder.name)))

    async def on_submit(self, interaction: Interaction) -> None:
        """Delete the folder."""
        problem = await service.delete_folder(self.requester, self.folder.id)
        if self.session.picker.folder == self.folder.id:
            self.session.picker.folder = filters.ALL
        await self.finish(interaction, problem, lt(self.language, "done.folder_deleted", name=self.folder.name))


class ImportModal(_CatalogModal):
    """Asks for a file made by "export" - and, for those who manage the server, whose template it becomes. It works the
    same on the template screen of the library and in the builders."""

    def __init__(self, session: CatalogSession, after: After, *, listed: PayloadKind | None = None) -> None:
        """`listed` is the one kind of template the screen lists, if it lists one only (a builder does): a file of the other
        kind is imported all the same, and the text that tells so says where to find the template."""
        super().__init__(session, after, title_key="modals.import.title")
        self.listed = listed
        self.file_upload: FileUpload = FileUpload(min_values=1, max_values=1)
        self.add_item(
            Label(
                text=lt(self.language, "modals.import.file"),
                description=lt(self.language, "modals.import.help"),
                component=self.file_upload,
            )
        )
        self.scope_select: Select | None = None
        if self.requester.manages_server:
            scope_select = _scope_select(session, TemplateScope.PERSONAL)
            self.scope_select = scope_select
            self.add_item(Label(text=lt(self.language, "save.scope.question"), component=scope_select))

    async def on_submit(self, interaction: Interaction) -> None:
        """Read the file and save the template it holds."""
        language, guild, listed = self.language, interaction.guild, self.listed
        assert guild is not None
        uploaded = self.file_upload.values
        if not uploaded:  # Discord asks for a file before it lets the modal go - but nothing is trusted that is not checked
            await self.finish(interaction, LibraryError.IMPORT_INVALID, "")
            return
        attachment = uploaded[0]
        if attachment.size > MAX_IMPORT_BYTES:
            await self.finish(interaction, LibraryError.IMPORT_TOO_LARGE, "")
            return
        try:
            data = await attachment.read()
        except HTTPException:
            await self.finish(interaction, LibraryError.IMPORT_INVALID, "")
            return

        read = transfer.import_template(data, guild)
        if isinstance(read, LibraryError):
            await self.finish(interaction, read, "")
            return
        imported: transfer.ImportedTemplate = read  # declared, so that `save` below knows it is no error either

        scope = _chosen_scope(self.scope_select)

        async def save(follow_up: Interaction, after: After) -> None:
            """Save the template of the file - and tell what came of it."""
            saved = await service.save_template(
                self.requester, scope=scope, name=imported.name, icon=imported.icon, payload=imported.payload
            )
            if isinstance(saved, LibraryError):
                await after(follow_up, None, error_text(language, saved))
                return

            text = lt(language, "import.done", name=imported.name)
            kind = service.payload_kind(imported.payload)
            if listed is not None and kind is not listed:
                text += f"\n{lt(language, 'import.other_kind', kind=lt(language, f'kind.{kind.value}'))}"
            if imported.left_out:
                text += f"\n{lt(language, 'import.left_out', count=imported.left_out)}"
            if imported.dropped:
                text += f"\n{lt(language, 'import.dropped', count=imported.dropped)}"
            await after(follow_up, text, None)

        if await service.replaces_template(self.requester, scope, imported.payload, imported.name):
            await self.after.ask(interaction, imported.name, save)
            return
        await save(interaction, self.after)
