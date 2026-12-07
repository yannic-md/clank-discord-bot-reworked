from collections.abc import Awaitable, Callable, Sequence

from discord import ButtonStyle, Interaction, SelectOption
from discord.ui import Modal, TextInput

from core.discord_api.limits import (
    COMPONENT_SIZE_OVERHEAD,
    MAX_MESSAGE_COMPONENTS_SIZE,
    MAX_SELECT_ITEMS,
    MAX_SELECT_OPTION_DESCRIPTION,
    MESSAGE_SIZE_OVERHEAD,
)
from core.enums.language import SupportedLanguage
from features.misc.builder.formatting import format_date
from features.misc.builder.interactive.editor.screens.controls import button, dropdown
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters
from features.misc.builder.library.core.filters import LibraryFilter
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog, TemplateKey, TemplateScope
from features.misc.builder.library.ui.size import option_size, select_size
from features.misc.builder.library.ui.state import PickerState
from features.misc.builder.templates import MAX_TEMPLATE_NAME_LENGTH

Refresh = Callable[[Interaction], Awaitable[None]]
"""Shows the screen of the picker again - with the state it has now."""
OnSelect = Callable[[Interaction, LibraryEntry], Awaitable[None]]
"""What happens once a template was chosen."""

_FOLDER_PREFIX: str = "f"
SCOPE_EMOJIS: dict[TemplateScope | None, str] = {
    None: "🌐",
    TemplateScope.PERSONAL: "👤",
    TemplateScope.SERVER: "🏠",
}
BUILT_IN_FOLDERS: tuple[tuple[str, str], ...] = (
    (filters.ALL, "🗂️"),
    (filters.FAVOURITES, "⭐"),
    (filters.PERSONAL, SCOPE_EMOJIS[TemplateScope.PERSONAL]),
    (filters.SERVER, SCOPE_EMOJIS[TemplateScope.SERVER]),
    (filters.ALPHABETICAL, "🔤"),
    (filters.CREATED, "🕒"),
)
"""The built-in entries of the folder dropdown - what they show - and their emoji."""
TOOLS_SIZE: int = 450
"""What the buttons of the picker (the pages, the search - and a screen that draws them itself) may count at most."""


def next_kind(state: PickerState, kinds: Sequence[PayloadKind]) -> None:
    """Switch the state to the next kind of template: every kind in turn, then all of them again."""
    order = (None, *kinds)
    state.kind = order[(order.index(state.kind) + 1) % len(order)]
    state.page = 0


def folder_value(folder: str | int) -> str:
    """A folder as the value of an option of the folder dropdown."""
    return folder if isinstance(folder, str) else f"{_FOLDER_PREFIX}{folder}"


def folder_from_value(value: str) -> str | int:
    """The folder an option value of the folder dropdown stands for (everything unknown is "all templates")."""
    if value in (name for name, _ in BUILT_IN_FOLDERS):
        return value
    number = value.removeprefix(_FOLDER_PREFIX)
    return int(number) if value.startswith(_FOLDER_PREFIX) and number.isdecimal() else filters.ALL


def entry_description(
    language: SupportedLanguage, catalog: TemplateCatalog, entry: LibraryEntry, *, with_kind: bool = False
) -> str | None:
    """What an option says below the name of a template, the parts set apart by dots: whose it is, the kind of template
    (where templates of both kinds are listed - `with_kind`), the day it was made, and in which folder."""
    parts = [f"{SCOPE_EMOJIS[entry.scope]} {lt(language, f'scope.{entry.scope.value}')}"]
    if with_kind:
        parts.append(lt(language, f"kind.{entry.kind.value}"))
    if entry.created_at is not None:
        parts.append(lt(language, "picker.created", date=format_date(language, entry.created_at)))
    folder = catalog.folder(entry.folder_id)
    if folder is not None:
        parts.append(f"{folder.emoji} {folder.name}")
    return " · ".join(parts)[:MAX_SELECT_OPTION_DESCRIPTION]


def folder_options(
    language: SupportedLanguage, catalog: TemplateCatalog, current: str | int, *, with_owners: bool = True
) -> list[SelectOption]:
    """The entries of the folder dropdown: the built-in views, then the folders of the user and of the server - each with
    a few words on what it shows. The library caps the folders so that all of them fit. A list of the templates of one
    owner has no use for the views of the owners (`with_owners`)."""
    options = [
        SelectOption(
            label=lt(language, f"folders.{name}"),
            value=name,
            emoji=emoji,
            description=lt(language, f"folders.description.{name}"),
        )
        for name, emoji in BUILT_IN_FOLDERS
        if with_owners or name not in (filters.PERSONAL, filters.SERVER)
    ]
    for folder in catalog.folders:
        count = sum(1 for entry in catalog.entries if entry.folder_id == folder.id)
        scope = f"{SCOPE_EMOJIS[folder.scope]} {lt(language, f'scope.{folder.scope.value}')}"
        options.append(
            SelectOption(
                label=folder.name[:100],
                value=folder_value(folder.id),
                emoji=folder.emoji,
                description=lt(language, "folders.description.folder", count=count, scope=scope)[
                    :MAX_SELECT_OPTION_DESCRIPTION
                ],
            )
        )
    for option in options:
        option.default = option.value == folder_value(current)
    return options[:MAX_SELECT_ITEMS]


class SearchModal(Modal):
    """Asks for the text to search the templates for; an empty text ends the search."""

    def __init__(self, language: SupportedLanguage, state: PickerState, refresh: Refresh) -> None:
        """`state` is changed by the search, `refresh` shows the picker again."""
        super().__init__(title=lt(language, "search.title"))
        self.state = state
        self.refresh = refresh
        self.query_input: TextInput = TextInput(
            label=lt(language, "search.question"),
            placeholder=lt(language, "search.placeholder"),
            required=False,
            max_length=MAX_TEMPLATE_NAME_LENGTH,  # no name is longer - so nothing longer is worth searching for
            default=state.query or None,
        )
        self.add_item(self.query_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Remember the text and show the first page of what matches."""
        self.state.query = self.query_input.value.strip()
        self.state.page = 0
        await self.refresh(interaction)


class TemplatePicker:
    """Builds the controls to choose a template from a catalog: see the module's text."""

    def __init__(
        self,
        language: SupportedLanguage,
        catalog: TemplateCatalog,
        state: PickerState,
        *,
        kinds: Sequence[PayloadKind],
        max_rows: int,
        on_select: OnSelect,
        refresh: Refresh,
        with_search: bool = True,
        tools_row: bool = True,
        with_owners: bool = True,
        search_in_row: bool = True,
        reserved: int = MESSAGE_SIZE_OVERHEAD,
    ) -> None:
        """`kinds` are the kinds of template the screen can use, `max_rows` how many rows of controls it has room for
        (the picker uses as few as it needs). `on_select` runs when a template was chosen, `refresh` shows the screen
        again after anything else changed. `reserved` is what the rest of the message counts for Discord - the
        `items_size` of the other components of the screen (a message of nothing else counts `MESSAGE_SIZE_OVERHEAD`).
        A screen that has a search of its own leaves `with_search` off. A screen that wants the buttons - the search and
        the pages - somewhere else than below the dropdowns turns `tools_row` off, takes them from `search_control` and
        `page_controls` and has the whole of `max_rows` for the dropdowns. A screen whose catalog holds the templates of
        one owner only leaves `with_owners` off: there is nothing to tell apart. A screen that puts the search somewhere
        else than in the row of the picker's buttons turns `search_in_row` off and takes the button from
        `search_control`."""
        self.language = language
        self.catalog = catalog
        self.state = state
        self.kinds = tuple(kinds)
        self.max_rows = max(max_rows, 2)
        self.on_select = on_select
        self.refresh = refresh
        self.with_search = with_search
        self.tools_row = tools_row
        self.with_owners = with_owners
        self.search_in_row = search_in_row

        # The row of buttons (if the picker draws it) takes one of the rows. With room for no more than one dropdown and
        # that row, there is none for the folders.
        wants_folders = (
            bool(catalog.folders)
            or (with_owners and catalog.has_server_templates)
            or any(entry.favourite for entry in catalog.entries)
        )
        room = self.max_rows - int(tools_row)
        self.has_folder_row = wants_folders and room >= 2
        self.dropdown_rows = room - int(self.has_folder_row)
        self.max_per_page = self.dropdown_rows * MAX_SELECT_ITEMS

        self.visible: list[LibraryEntry] = filters.select_entries(catalog.entries, state.filter(self.kinds))
        self._both_kinds = len(self.kinds) > 1 and state.kind is None  # then it is worth saying which is which
        folders_size = select_size(self._folder_options(), lt(language, "folders.placeholder")) if self.has_folder_row else 0
        self._pages = self._cut_pages(MAX_MESSAGE_COMPONENTS_SIZE - reserved - TOOLS_SIZE - folders_size)
        self._starts = [sum(len(page) for page in self._pages[:number]) for number in range(len(self._pages))]
        state.page = min(max(state.page, 0), len(self._pages) - 1)

    @property
    def pages(self) -> int:
        """How many pages the templates that pass the filters make."""
        return len(self._pages)

    def _option(self, entry: LibraryEntry) -> SelectOption:
        """The option of a dropdown that stands for a template."""
        return SelectOption(
            label=entry.name[:100],
            value=entry.key.encode(),
            emoji=entry.icon,
            description=entry_description(self.language, self.catalog, entry, with_kind=self._both_kinds),
            default=entry.key == self.state.selected,
        )

    def _cut_pages(self, budget: int) -> list[list[LibraryEntry]]:
        """The templates in pages: one holds as many as the rows allow - or fewer, where the dropdowns would take more than
        `budget` of what Discord counts. A page holds one template at least, however large it is. There is always a page,
        even an empty one."""
        # what a dropdown costs besides its options: itself, its row and its placeholder (at its longest)
        total = len(self.visible)
        opening = select_size([], lt(self.language, "picker.range", first=total, last=total))
        opening += COMPONENT_SIZE_OVERHEAD
        pages: list[list[LibraryEntry]] = [[]]
        used = 0
        for entry in self.visible:
            page = pages[-1]
            size = option_size(self._option(entry))
            cost = size + (opening if len(page) % MAX_SELECT_ITEMS == 0 else 0)  # it opens a dropdown
            if page and (len(page) >= self.max_per_page or used + cost > budget):
                page = []
                pages.append(page)
                used, cost = 0, size + opening
            page.append(entry)
            used += cost
        return pages

    @property
    def chosen(self) -> LibraryEntry | None:
        """The template that is chosen, if it is still in the catalog."""
        return self.catalog.entry(self.state.selected)

    def rows(self) -> list[list[Control]]:
        """The rows of controls, top to bottom: the folders, the dropdowns with the templates, and - if the picker draws
        them and there is any - the buttons that search and turn the pages."""
        rows: list[list[Control]] = []
        if self.has_folder_row:
            rows.append([self._folder_dropdown()])
        rows.extend([control] for control in self._template_dropdowns())
        if self.tools_row and (tools := self._tool_buttons()):
            rows.append(tools)
        return rows

    def _page_entries(self) -> list[LibraryEntry]:
        """The templates of the page that is shown."""
        return self._pages[self.state.page]

    def _template_dropdowns(self) -> list[Control]:
        """The dropdowns of the page, each with the next 25 templates - or one that is disabled and says there is none."""
        page = self._page_entries()
        if not page:
            placeholder = lt(self.language, "picker.none_found" if self._filtered() else "picker.empty")
            return [dropdown("tpl_select_0", self._on_template, options=[], placeholder=placeholder, disabled=True)]

        controls: list[Control] = []
        offset = self._starts[self.state.page]
        for number, start in enumerate(range(0, len(page), MAX_SELECT_ITEMS)):
            chunk = page[start : start + MAX_SELECT_ITEMS]
            options = [self._option(entry) for entry in chunk]
            first, last = offset + start + 1, offset + start + len(chunk)
            placeholder = (
                lt(self.language, "picker.range", first=first, last=last)
                if len(self.visible) > MAX_SELECT_ITEMS
                else lt(self.language, "picker.select")
            )
            controls.append(dropdown(f"tpl_select_{number}", self._on_template, options=options, placeholder=placeholder))
        return controls

    def _filtered(self) -> bool:
        """Whether a filter hides some of the templates there are."""
        return self.state.filter(self.kinds) != LibraryFilter(kind=self.kinds[0] if len(self.kinds) == 1 else None)

    async def _on_template(self, interaction: Interaction, values: list[str]) -> None:
        """A template was chosen from one of the dropdowns."""
        key = TemplateKey.decode(values[0]) if values else None
        entry = self.catalog.entry(key)
        if entry is None:  # it was deleted meanwhile
            await self.refresh(interaction)
            return
        self.state.selected = entry.key
        await self.on_select(interaction, entry)

    def _folder_options(self) -> list[SelectOption]:
        """The entries of the dropdown that narrows the list down to a folder."""
        return folder_options(self.language, self.catalog, self.state.folder, with_owners=self.with_owners)

    def _folder_dropdown(self) -> Control:
        """The dropdown that narrows the list down to a folder."""

        async def on_folder(interaction: Interaction, values: list[str]) -> None:
            """Show the first page of the chosen folder."""
            self.state.folder = folder_from_value(values[0]) if values else filters.ALL
            self.state.page = 0
            await self.refresh(interaction)

        return dropdown(
            "tpl_folder",
            on_folder,
            options=self._folder_options(),
            placeholder=lt(self.language, "folders.placeholder"),
        )

    def _tool_buttons(self) -> list[Control]:
        """The row of buttons: the pages and the search."""
        search = self.search_control() if self.search_in_row else None
        return [*self.page_controls(), *([search] if search is not None else [])]

    def page_controls(self) -> list[Control]:
        """The two buttons that turn the pages - none while everything fits on one."""
        language, state = self.language, self.state
        buttons: list[Control] = []

        def turn(step: int) -> Callable[[Interaction], Awaitable[None]]:
            """The callback that goes `step` pages on."""

            async def on_turn(interaction: Interaction) -> None:
                """Show another page."""
                state.page = min(max(state.page + step, 0), self.pages - 1)
                await self.refresh(interaction)

            return on_turn

        if self.pages > 1:
            buttons.append(
                button(
                    "tpl_prev",
                    turn(-1),
                    label=f"{state.page + 1}/{self.pages}",
                    style=ButtonStyle.gray,
                    emoji="◀️",
                    disabled=state.page == 0,
                )
            )
            buttons.append(
                button(
                    "tpl_next",
                    turn(1),
                    label=lt(language, "picker.next"),
                    style=ButtonStyle.gray,
                    emoji="▶️",
                    disabled=state.page >= self.pages - 1,
                )
            )

        return buttons

    def search_control(self) -> Control | None:
        """The button that asks what to search for - none on a screen that has a search of its own."""
        if not self.with_search:
            return None

        language, state = self.language, self.state

        async def on_search(interaction: Interaction) -> None:
            """Ask what to search for."""
            await interaction.response.send_modal(SearchModal(language, state, self.refresh))

        search_label = f"“{state.query}”" if state.query else lt(language, "picker.search")
        return button(
            "tpl_search",
            on_search,
            label=search_label[:80],
            style=ButtonStyle.blurple if state.query else ButtonStyle.gray,
            emoji="🔍",
        )
