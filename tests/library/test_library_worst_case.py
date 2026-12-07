from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord.ui import ActionRow, Select, TextDisplay

from core.discord_api.limits import (
    BUILT_IN_FOLDER_ENTRIES,
    MAX_FOLDERS_PER_OWNER,
    MAX_MESSAGE_COMPONENTS_SIZE,
    MAX_SELECT_ITEMS,
    MAX_SELECT_OPTION_DESCRIPTION,
    MAX_SELECT_OPTION_LABEL,
    MAX_TEMPLATES_PERSONAL,
    MAX_TEMPLATES_SERVER,
    MAX_V2_TOTAL_COMPONENTS,
    MAX_V2_TOTAL_TEXT_LENGTH,
)
from core.enums.language import SupportedLanguage
from features.misc.builder.library.core import filters
from features.misc.builder.library.core.models import TemplateScope
from features.misc.builder.library.ui.picker import TemplatePicker
from features.misc.builder.library.ui.screen import KINDS, PICKER_ROWS, LibraryView
from features.misc.builder.library.ui.session import LibrarySession
from features.misc.builder.library.ui.size import view_size
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import component_total
from tests.library.test_library_screen import _session, _view
from tests.library_support import GUILD, FakeLibraryDb

LONG = "n" * 80


@pytest.fixture
def full_library(library_db: FakeLibraryDb) -> FakeLibraryDb:
    """A library with as many templates and folders as there may be, with names as long as they may be."""
    mine = [library_db.add_folder(f"Mine {number}" + "x" * 40) for number in range(MAX_FOLDERS_PER_OWNER)]
    ours = [
        library_db.add_folder(f"Ours {number}" + "x" * 40, user_id=0, guild_id=GUILD)
        for number in range(MAX_FOLDERS_PER_OWNER)
    ]
    for number in range(MAX_TEMPLATES_PERSONAL):
        library_db.add_embed(f"Mine {number:03} {LONG}", folder_id=mine[number % len(mine)])
    for number in range(MAX_TEMPLATES_SERVER):
        library_db.add_server_embed(f"Ours {number:03} {LONG}", folder_id=ours[number % len(ours)])
    return library_db


async def _screen(
    language: SupportedLanguage, *, chosen: bool = False, folder: str | int | None = None, page: int = 0
) -> tuple[LibraryView, LibrarySession]:
    """The screen - with a long notice and a long error on it, as the most it can show. `folder` is a view or the number of
    a folder of the user (`0` is the first), as the dropdown has it, `page` the page of the templates."""
    session = _session()
    session.language = language
    session.picker.page = page
    catalog = await load_catalog(session)
    if isinstance(folder, int):
        folder = catalog.folders_of(TemplateScope.PERSONAL)[folder].id
    if folder is not None:
        session.picker.folder = folder
    if chosen:
        session.picker.selected = catalog.entries[0].key
    return await _view(session, notice="n" * 300, error="e" * 300), session


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("state", [{}, {"chosen": True}, {"folder": 0}, {"folder": filters.SERVER}])
async def test_the_fullest_screen_fits_the_components_and_the_texts_of_a_message(
    full_library: FakeLibraryDb, language: SupportedLanguage, state: dict[str, Any]
) -> None:
    view, _ = await _screen(language, **state)

    texts = [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]
    assert component_total(view) <= MAX_V2_TOTAL_COMPONENTS
    assert sum(len(text) for text in texts) <= MAX_V2_TOTAL_TEXT_LENGTH
    assert sum(isinstance(child, ActionRow) for child in view.children) <= MAX_V2_TOTAL_COMPONENTS // 2


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_dropdown_of_the_fullest_screen_stays_within_what_discord_allows(
    full_library: FakeLibraryDb, language: SupportedLanguage
) -> None:
    view, _ = await _screen(language)

    selects = [child for child in view.walk_children() if isinstance(child, Select)]
    options = [option for select in selects for option in select.options]
    assert 2 <= len(selects) <= PICKER_ROWS - 1  # the folders and the dropdowns of templates - the last row turns the pages
    assert all(len(select.options) <= MAX_SELECT_ITEMS for select in selects)
    assert all(len(option.label) <= MAX_SELECT_OPTION_LABEL for option in options)
    assert all(len(option.description or "") <= MAX_SELECT_OPTION_DESCRIPTION for option in options)
    assert len({option.value for select in selects[1:] for option in select.options}) == sum(
        len(select.options) for select in selects[1:]
    )


async def test_the_folder_dropdown_holds_every_view_and_every_folder_there_may_be(full_library: FakeLibraryDb) -> None:
    view, _ = await _screen(SupportedLanguage.ENGLISH)

    selects = [child for child in view.walk_children() if isinstance(child, Select)]
    (folders,) = [select for select in selects if select.options[0].value == "all"]

    assert len(folders.options) == BUILT_IN_FOLDER_ENTRIES + 2 * MAX_FOLDERS_PER_OWNER <= MAX_SELECT_ITEMS


def _picker(session: LibrarySession) -> TemplatePicker:
    """The picker of the screen, as it is made for the session (its size is for the screen with nothing else on it)."""
    assert session.catalog is not None
    return TemplatePicker(
        session.language,
        session.catalog,
        session.picker,
        kinds=KINDS,
        max_rows=PICKER_ROWS,
        on_select=AsyncMock(),
        refresh=AsyncMock(),
        with_search=False,
    )


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("state", [{}, {"chosen": True}, {"folder": filters.SERVER}])
async def test_no_page_of_the_fullest_screen_is_larger_than_discord_takes(
    full_library: FakeLibraryDb, language: SupportedLanguage, state: dict[str, Any]
) -> None:
    """Discord refuses a message whose components count more than `MAX_MESSAGE_COMPONENTS_SIZE` - with names as long as
    they may be, a page of 150 templates would be more than twice as much."""
    _, session = await _screen(language, **state)
    pages = _picker(session).pages
    assert pages > 1  # with names of this length not everything fits one page

    for page in range(pages):
        view, _ = await _screen(language, page=page, **state)
        assert view_size(view) <= MAX_MESSAGE_COMPONENTS_SIZE, f"page {page + 1} of {pages}"


@pytest.mark.parametrize(
    ("view_name", "total"),
    [(filters.PERSONAL, MAX_TEMPLATES_PERSONAL), (filters.SERVER, MAX_TEMPLATES_SERVER), (filters.ALL, 200)],
)
async def test_every_template_of_the_fullest_library_is_reached_by_turning_the_page(
    full_library: FakeLibraryDb, view_name: str, total: int
) -> None:
    _, session = await _screen(SupportedLanguage.ENGLISH, folder=view_name)
    picker = _picker(session)
    assert len(picker.visible) == total

    reached: list[str] = []
    for page in range(picker.pages):
        session.picker.page = page
        shown: list[str] = []
        for row in picker.rows():
            for control in row:
                item = control.item
                if control.name.startswith("tpl_select") and isinstance(item, Select):
                    shown += [option.value for option in item.options]
        assert shown, f"page {page + 1} is empty"
        reached += shown

    assert sorted(reached) == sorted(entry.key.encode() for entry in picker.visible)  # all of them - and none twice
