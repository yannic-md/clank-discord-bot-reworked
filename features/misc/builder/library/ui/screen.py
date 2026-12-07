import contextlib
import io
from collections.abc import Awaitable, Callable

from discord import (
    AllowedMentions,
    ButtonStyle,
    Colour,
    File,
    HTTPException,
    Interaction,
    Message,
    NotFound,
    SeparatorSpacing,
)
from discord.ui import ActionRow, Button, Container, Item, LayoutView, Select, Separator, TextDisplay, View
from discord.utils import MISSING, escape_markdown, escape_mentions

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS
from core.enums.language import SupportedLanguage
from core.setup.errors import error_handler
from features.misc.builder.interactive.editor.screens.controls import Callback, button
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import service
from features.misc.builder.library.core.capacity import capacity_text
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import Folder, LibraryEntry, LibraryError, TemplateCatalog, TemplateScope
from features.misc.builder.library.operations import editing, sending, transfer
from features.misc.builder.library.ui.actions import chosen_folder, open_action
from features.misc.builder.library.ui.details import TemplateDetails, details_sections, load_details
from features.misc.builder.library.ui.dialogs.modals import After
from features.misc.builder.library.ui.dialogs.overwrite import OverwriteView
from features.misc.builder.library.ui.picker import TemplatePicker, next_kind
from features.misc.builder.library.ui.session import LibrarySession, TemplateAction
from features.misc.builder.library.ui.size import view_size
from features.misc.builder.library.ui.template_screens import load_catalog, requester_of
from features.misc.builder.session import BUILDER_VIEW_TIMEOUT

PICKER_ROWS: int = 6
"""How many rows the picker may take: the folders, four dropdowns of 25 templates and the buttons. The screen has Discord's
40 components to spend, and its own boxes and two rows of buttons take the others."""
KINDS: tuple[PayloadKind, ...] = (PayloadKind.EMBED, PayloadKind.CONTAINER)
"""The kinds of template the screen lists - both."""
BACK_COMPONENTS: int = 2
"""What the "back" button of a preview costs of the 40 components of a message: its row and itself."""


def stop_screen(screen: LayoutView | None) -> None:
    """Stop listening to a screen that another one takes the place of (there may be none)."""
    if screen:
        screen.stop()


async def dismiss(interaction: Interaction) -> None:
    """Take away the message the button is on - a preview, which is only there to be looked at."""
    await interaction.response.defer()
    with contextlib.suppress(HTTPException, NotFound):
        await interaction.delete_original_response()


def back_button(language: SupportedLanguage, callback: Callback = dismiss) -> Control:
    """The button that goes back."""
    return button("tpl_back", callback, label=lt(language, "buttons.back"), style=ButtonStyle.gray, emoji="◀️")


class LibraryView(LayoutView):
    """The template screen. It only shows the buttons that can be pressed now: while no template is chosen those of the
    library (searching, the kind of template, a new folder, an import - and, once a folder is chosen, changing that
    folder); with one chosen, those for the template, in two groups - what to do with it, and what else. They sit above the
    picker, right below the boxes with the texts."""

    message: Message | None = None

    def __init__(
        self,
        session: LibrarySession,
        *,
        notice: str | None = None,
        error: str | None = None,
        details: TemplateDetails | None = None,
    ) -> None:
        """`notice` is a text for what was done just now (a green box), `error` for what went wrong (a red one). `details`
        are what is known about the chosen template, which the screen tells."""
        super().__init__(timeout=BUILDER_VIEW_TIMEOUT)
        self.session = session
        language = session.language

        catalog = session.catalog or TemplateCatalog(session.slashcmd_author_id, session.guild_id)
        chosen = catalog.entry(session.picker.selected)
        if chosen is not None and details is not None:
            self.add_item(self._template_box(chosen, catalog, details))
        else:
            heading = f"### {lt(language, 'screen.title')}\n{lt(language, 'screen.description')}\n"
            heading += capacity_text(language, catalog)
            self.add_item(Container(TextDisplay(heading), accent_colour=Colour.blurple()))
        if notice:
            self.add_item(Container(TextDisplay(notice), accent_colour=Colour.green()))
        if error:
            self.add_item(Container(TextDisplay(error), accent_colour=Colour.red()))

        for controls in self._action_rows(chosen, chosen_folder(session)):
            self.add_item(ActionRow(*(control.item for control in controls)))

        picker = TemplatePicker(
            language,
            catalog,
            session.picker,
            kinds=KINDS,
            max_rows=PICKER_ROWS,
            on_select=self._on_template,
            refresh=self._show_again,
            with_search=False,  # the screen has a button for it
            reserved=view_size(self),  # the boxes and the buttons above the dropdowns
        )
        for controls in picker.rows():
            self.add_item(ActionRow(*(control.item for control in controls)))

    def _template_box(self, chosen: LibraryEntry, catalog: TemplateCatalog, details: TemplateDetails) -> Container:
        """The box about the chosen template: its emoji and name as the title, then what it is and what is in it - each
        block set apart by a line."""
        language = self.session.language
        name = escape_mentions(escape_markdown(chosen.name))
        title = f"### {chosen.icon} ~ {name}\n{lt(language, 'screen.template_description')}"
        general, content = details_sections(language, catalog, details)
        return Container(
            TextDisplay(title),
            Separator(visible=True, spacing=SeparatorSpacing.small),
            TextDisplay(general),
            Separator(visible=True, spacing=SeparatorSpacing.small),
            TextDisplay(content),
            accent_colour=Colour.blurple(),
        )

    # ------------------------------------------------------------------ the buttons

    def _action_rows(self, chosen: LibraryEntry | None, folder: Folder | None) -> list[list[Control]]:
        """The rows of buttons that make sense now, one for each group of them."""
        language = self.session.language
        manages_server = requester_of(self.session).manages_server

        def modal_button(
            name: str, action: TemplateAction, label: str, emoji: str, style: ButtonStyle = ButtonStyle.gray
        ) -> Control:
            """A button that asks what the action needs to know."""

            async def on_press(interaction: Interaction) -> None:
                """Open the modal of the action."""
                await open_action(self.session, interaction, action, chosen, presenter(self.session, edit=True))

            return button(name, on_press, label=label, style=style, emoji=emoji)

        def plain_button(
            name: str, callback: Callback, label: str, emoji: str, style: ButtonStyle = ButtonStyle.gray
        ) -> Control:
            """A button that does what it says at once."""
            return button(name, callback, label=label, style=style, emoji=emoji)

        if chosen is None:
            kind = self.session.picker.kind.value if self.session.picker.kind else "all"
            library = [
                modal_button("tpl_search", TemplateAction.SEARCH, self._search_label(), "🔍"),
                plain_button(
                    "tpl_kind",
                    self._on_kind,
                    lt(language, "buttons.kind", kind=lt(language, f"kind.filter.{kind}")),
                    "🧩",
                    ButtonStyle.blurple,
                ),
                modal_button(
                    "tpl_folder_new", TemplateAction.NEW_FOLDER, lt(language, "buttons.folder_new"), "➕", ButtonStyle.green
                ),
                modal_button("tpl_import", TemplateAction.IMPORT, lt(language, "buttons.import"), "📥"),
            ]
            if folder is None or not (folder.scope is TemplateScope.PERSONAL or manages_server):
                return [library]
            return [
                library,
                [
                    modal_button(
                        "tpl_folder_rename", TemplateAction.RENAME_FOLDER, lt(language, "buttons.folder_rename"), "✏️"
                    ),
                    modal_button(
                        "tpl_folder_delete",
                        TemplateAction.DELETE_FOLDER,
                        lt(language, "buttons.folder_delete"),
                        "🧹",
                        ButtonStyle.red,
                    ),
                ],
            ]

        # The templates of the server may only be changed by those who manage it - for everybody else there is no button.
        changeable = chosen.scope is TemplateScope.PERSONAL or manages_server
        use = [
            back_button(language, self._on_back),
            modal_button("tpl_send", TemplateAction.SEND, lt(language, "buttons.send"), "📨", ButtonStyle.green),
        ]
        if changeable:
            use += [
                plain_button("tpl_content", self._on_content, lt(language, "buttons.content"), "📝", ButtonStyle.blurple),
                modal_button("tpl_edit", TemplateAction.EDIT, lt(language, "buttons.edit"), "✏️", ButtonStyle.blurple),
                modal_button("tpl_delete", TemplateAction.DELETE, lt(language, "buttons.delete"), "🗑️", ButtonStyle.red),
            ]
        favourite = (
            plain_button("tpl_favourite", self._on_favourite, lt(language, "buttons.unfavourite"), "⭐")
            if chosen.favourite
            else plain_button(
                "tpl_favourite", self._on_favourite, lt(language, "buttons.favourite"), "⭐", ButtonStyle.blurple
            )
        )
        more = [
            favourite,
            plain_button("tpl_preview", self._on_preview, lt(language, "buttons.preview"), "👁️"),
            modal_button("tpl_duplicate", TemplateAction.DUPLICATE, lt(language, "buttons.duplicate"), "📑"),
            plain_button("tpl_export", self._on_export, lt(language, "buttons.export"), "📤"),
        ]
        return [use, more]

    def _search_label(self) -> str:
        """The label of the search button: what is searched for, if something is."""
        query = self.session.picker.query
        return f"“{query}”"[:80] if query else lt(self.session.language, "buttons.search")

    # ------------------------------------------------------------------ what happens

    async def _show_again(self, interaction: Interaction) -> None:
        """Show the screen again, with what the picker was told."""
        await present(interaction, self.session, edit=True)

    async def _on_back(self, interaction: Interaction) -> None:
        """Let go of the chosen template - back to the screen of the library."""
        self.session.picker.selected = None
        await present(interaction, self.session, edit=True)

    async def _on_kind(self, interaction: Interaction) -> None:
        """Switch to the next kind of template - embeds, containers, all of them."""
        next_kind(self.session.picker, KINDS)
        await present(interaction, self.session, edit=True)

    async def _on_template(self, interaction: Interaction, _entry: LibraryEntry) -> None:
        """A template was chosen: show the screen with it selected (the picker has marked it - the entry is not needed)."""
        await present(interaction, self.session, edit=True)

    def _chosen(self) -> LibraryEntry | None:
        """The template that is chosen, if it is still there."""
        return self.session.catalog.entry(self.session.picker.selected) if self.session.catalog is not None else None

    async def _nothing_chosen(self, interaction: Interaction) -> None:
        """Say that there is no template chosen (it is gone, since the screen was built)."""
        await present(interaction, self.session, edit=True, error=lt(self.session.language, "picker.nothing_chosen"))

    async def _refused(self, interaction: Interaction, problem: LibraryError) -> None:
        """Show the screen again with the reason for what was refused."""
        await load_catalog(self.session)
        await present(interaction, self.session, edit=True, error=error_text(self.session.language, problem))

    async def _on_preview(self, interaction: Interaction) -> None:
        """Show how the chosen template looks - to the person only - with the variables filled for them. The message has
        a button to go back below it, if the message has room left for one."""
        entry = self._chosen()
        session = self.session
        if entry is None:
            await self._nothing_chosen(interaction)
            return

        guild = interaction.guild
        assert guild is not None
        message = await sending.shown_message(
            requester_of(session), entry, member=session.slashcmd_author, guild=guild, channel=session.slashcmd_channel
        )
        if isinstance(message, LibraryError):
            await self._refused(interaction, message)
            return
        await service.mark_used(requester_of(session), entry.key)

        back = back_button(session.language)
        if message.view is not None:
            layout = message.view
            if sum(1 for _ in layout.walk_children()) + BACK_COMPONENTS <= MAX_V2_TOTAL_COMPONENTS:
                layout.add_item(ActionRow(back.item))
                layout.timeout = BUILDER_VIEW_TIMEOUT  # it waits for a click now, and not forever
            await interaction.response.send_message(view=layout, ephemeral=True)
            return

        buttons = View(timeout=BUILDER_VIEW_TIMEOUT)
        buttons.add_item(back.item)
        await interaction.response.send_message(
            content=message.content or MISSING,
            embeds=message.embeds or MISSING,
            view=buttons,
            ephemeral=True,
            allowed_mentions=AllowedMentions.none(),
        )

    async def _on_content(self, interaction: Interaction) -> None:
        """Open the chosen template in its builder - on a message of its own - to change what it says."""
        entry = self._chosen()
        if entry is None:
            await self._nothing_chosen(interaction)
            return
        await editing.open_in_builder(interaction, self.session.language, entry)

    async def _on_favourite(self, interaction: Interaction) -> None:
        """Make the chosen template a favourite - or not."""
        entry = self._chosen()
        if entry is None:
            await self._nothing_chosen(interaction)
            return

        language = self.session.language
        problem = await service.set_favourite(requester_of(self.session), entry.key, not entry.favourite)
        if problem is not None:
            await self._refused(interaction, problem)
            return
        await load_catalog(self.session)
        key = "done.unfavourited" if entry.favourite else "done.favourited"
        await present(interaction, self.session, edit=True, notice=lt(language, key, name=entry.name))

    async def _on_export(self, interaction: Interaction) -> None:
        """Send the chosen template as a file - to the person only."""
        entry = self._chosen()
        session = self.session
        if entry is None:
            await self._nothing_chosen(interaction)
            return

        record = await service.load_record(requester_of(session), entry.key)
        if isinstance(record, LibraryError):
            await self._refused(interaction, record)
            return
        data = transfer.export_template(record)
        await interaction.response.send_message(
            lt(session.language, "export.done", name=entry.name),
            file=File(io.BytesIO(data), filename=transfer.export_file_name(record)),
            ephemeral=True,
        )

    # ------------------------------------------------------------------ the end of the screen

    async def on_timeout(self) -> None:
        """Disable all buttons and dropdowns of the sent message once the screen expires."""
        if self.message is None:
            return

        for child in self.walk_children():
            if isinstance(child, Button | Select):
                child.disabled = True
        with contextlib.suppress(HTTPException, NotFound):
            await self.message.edit(view=self)

    async def on_error(self, interaction: Interaction, error: Exception, item: Item) -> None:
        """Forward unhandled errors to the central error handler."""
        await error_handler(interaction, error)  # type: ignore[arg-type]


async def present(
    interaction: Interaction,
    session: LibrarySession,
    *,
    edit: bool,
    notice: str | None = None,
    error: str | None = None,
) -> None:
    """Show the template screen: in place of the message the interaction came from (`edit`), or as a new message that only
    its author sees - which is how it starts."""
    chosen = session.catalog.entry(session.picker.selected) if session.catalog is not None else None
    details = await load_details(requester_of(session), chosen) if chosen is not None else None
    view = LibraryView(session, notice=notice, error=error, details=details)
    if session.active_view is not view:
        stop_screen(session.active_view)
    session.active_view = view

    if edit:
        await interaction.response.edit_message(view=view)
    else:
        await interaction.response.send_message(view=view, ephemeral=True)
    view.message = await interaction.original_response()


class Presenter:
    """What a modal calls when it is done: it loads the templates again - they may have changed - and shows the screen. It
    is also what asks before a template is replaced."""

    def __init__(self, session: LibrarySession, *, edit: bool) -> None:
        """`edit` says whether the screen replaces the message of the interaction - or is a message of its own."""
        self.session = session
        self.edit = edit

    async def __call__(self, interaction: Interaction, notice: str | None, error: str | None, /) -> None:
        """Show the screen again, with what the modal came to."""
        session = self.session
        await load_catalog(session)
        if session.catalog is not None and session.catalog.entry(session.picker.selected) is None:
            session.picker.selected = None
        await present(interaction, session, edit=self.edit, notice=notice, error=error)

    async def ask(
        self, interaction: Interaction, name: str, replace: Callable[[Interaction, After], Awaitable[None]], /
    ) -> None:
        """Put the question whether to replace the template `name` where the screen was. From the answer on the question is
        the message that is edited - by the screen that follows, whatever it was before."""
        session = self.session
        after = Presenter(session, edit=True)

        async def on_confirm(answer: Interaction) -> None:
            """Go on and replace the template."""
            await replace(answer, after)

        async def on_cancel(answer: Interaction) -> None:
            """Leave the template as it is, and show the screen."""
            await after(answer, None, None)

        view = OverwriteView(session.language, name, on_confirm=on_confirm, on_cancel=on_cancel)
        stop_screen(session.active_view)
        session.active_view = view

        if self.edit:
            await interaction.response.edit_message(view=view)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)
        view.message = await interaction.original_response()


def presenter(session: LibrarySession, *, edit: bool) -> Presenter:
    """What a modal calls when it is done: see `Presenter`."""
    return Presenter(session, edit=edit)
