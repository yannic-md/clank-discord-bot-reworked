from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from discord.ui import Button, Select

from core.discord_api.limits import (
    MAX_MESSAGE_COMPONENTS_SIZE,
    MAX_SELECT_ITEMS,
    MAX_SELECT_OPTION_DESCRIPTION,
    MESSAGE_SIZE_OVERHEAD,
)
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.formatting import format_date
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import Folder, TemplateCatalog
from features.misc.builder.library.ui.picker import SearchModal, TemplatePicker, entry_description, folder_options, next_kind
from features.misc.builder.library.ui.size import items_size
from features.misc.builder.library.ui.state import PickerState
from features.misc.builder.templates import MAX_TEMPLATE_NAME_LENGTH
from tests.interactive.screen_support import LANGUAGE, choose_value, make_interaction
from tests.library.test_library_models_and_filters import CONTAINER, EMBED, PERSONAL, SERVER, entry
from tests.shared_support import put

HEAD = "builder.library"


def _catalog(count: int = 3, **fields: Any) -> TemplateCatalog:
    return TemplateCatalog(1, 2, [entry(number, f"T{number:03}", **fields) for number in range(count)], [])


def _picker(
    catalog: TemplateCatalog,
    state: PickerState | None = None,
    *,
    kinds: tuple[PayloadKind, ...] = (EMBED,),
    max_rows: int = 4,
    reserved: int = MESSAGE_SIZE_OVERHEAD,
) -> tuple[TemplatePicker, AsyncMock, AsyncMock]:
    on_select, refresh = AsyncMock(), AsyncMock()
    picker = TemplatePicker(
        LANGUAGE,
        catalog,
        state or PickerState(),
        kinds=kinds,
        max_rows=max_rows,
        on_select=on_select,
        refresh=refresh,
        reserved=reserved,
    )
    return picker, on_select, refresh


def _selects(rows: list[list[Control]]) -> list[Select]:
    selects: list[Select] = []
    for row in rows:
        for control in row:
            item = control.item
            if isinstance(item, Select) and control.name != "tpl_folder":
                selects.append(item)
    return selects


def _buttons(rows: list[list[Control]]) -> dict[str, Control]:
    return {control.name: control for control in rows[-1]}


def _text(key: str, **variables: Any) -> str:
    from core.i18n.translator import translate

    return translate(LANGUAGE, f"{HEAD}.{key}", **variables)


# ------------------------------------------------------------------ the dropdowns


def test_a_few_templates_need_one_dropdown_and_a_row_of_buttons() -> None:
    picker, _, _ = _picker(_catalog(3))

    rows = picker.rows()

    assert len(rows) == 2 and len(_selects(rows)) == 1
    assert [option.label for option in _selects(rows)[0].options] == ["T000", "T001", "T002"]
    assert _selects(rows)[0].placeholder == _text("picker.select")


def test_more_than_25_templates_get_a_dropdown_for_each_25() -> None:
    picker, _, _ = _picker(_catalog(60))

    selects = _selects(picker.rows())

    assert [len(select.options) for select in selects] == [25, 25, 10]
    assert [control.name for row in picker.rows()[:-1] for control in row] == [
        "tpl_select_0",
        "tpl_select_1",
        "tpl_select_2",
    ]
    assert selects[1].placeholder == _text("picker.range", first=26, last=50)


def test_the_picker_uses_no_more_rows_than_it_was_given() -> None:
    for max_rows in (2, 4, 6):
        for with_folder in (False, True):
            catalog = _catalog(500)
            if with_folder:
                catalog.folders.append(Folder(1, "Welcome", "📁", PERSONAL))
            picker, _, _ = _picker(catalog, max_rows=max_rows)

            shown = sum(len(select.options) for select in _selects(picker.rows()))
            assert len(picker.rows()) <= max_rows
            assert 0 < shown <= picker.max_per_page
            if max_rows <= 4:  # short names: the rows are full before the message gets too large
                assert shown == picker.max_per_page


def test_a_template_is_marked_in_the_dropdown_when_it_is_chosen() -> None:
    catalog = _catalog(3)
    picker, _, _ = _picker(catalog, PickerState(selected=catalog.entries[1].key))

    assert [option.default for option in _selects(picker.rows())[0].options] == [False, True, False]
    assert picker.chosen is catalog.entries[1]


def test_what_the_user_chose_but_is_gone_is_not_chosen() -> None:
    picker, _, _ = _picker(_catalog(1), PickerState(selected=entry(99).key))

    assert picker.chosen is None


def test_an_option_tells_whose_template_it_is_and_where_it_is() -> None:
    catalog = TemplateCatalog(1, 2, [], [Folder(3, "Welcome", "📁", PERSONAL)])
    template = entry(1, scope=SERVER, folder=3)

    description = entry_description(LANGUAGE, catalog, template)

    assert description == f"🏠 {_text('scope.server')} · 📁 Welcome"
    assert entry_description(LANGUAGE, catalog, entry(2)) == f"👤 {_text('scope.personal')}"


def test_an_option_tells_the_day_the_template_was_made_the_way_the_language_writes_it() -> None:
    catalog = TemplateCatalog(1, 2, [], [Folder(3, "Welcome", "📁", PERSONAL)])
    template = entry(1, scope=SERVER, folder=3, created=datetime(2026, 12, 3, 14, 30))

    assert entry_description(SupportedLanguage.GERMAN, catalog, template) == (
        f"🏠 {translate(SupportedLanguage.GERMAN, f'{HEAD}.scope.server')} · Erstellt am: 03.12.2026 · 📁 Welcome"
    )
    assert entry_description(SupportedLanguage.ENGLISH, catalog, template) == (
        f"🏠 {translate(SupportedLanguage.ENGLISH, f'{HEAD}.scope.server')} · Created on: 2026-12-03 · 📁 Welcome"
    )


def test_an_option_can_tell_the_kind_of_template_between_the_owner_and_the_day() -> None:
    catalog = TemplateCatalog(1, 2, [], [])

    assert entry_description(LANGUAGE, catalog, entry(1), with_kind=True) == f"👤 {_text('scope.personal')} · Embed"
    container = entry(2, kind=CONTAINER, scope=SERVER)
    assert entry_description(LANGUAGE, catalog, container, with_kind=True) == f"🏠 {_text('scope.server')} · Container"
    assert entry_description(LANGUAGE, catalog, container) == f"🏠 {_text('scope.server')}"  # not asked for: not told


def test_the_kind_comes_after_the_owner_and_before_the_day_and_the_folder_each_set_apart_by_a_dot() -> None:
    catalog = TemplateCatalog(1, 2, [], [Folder(3, "Welcome", "📁", PERSONAL)])
    template = entry(1, kind=CONTAINER, folder=3, created=datetime(2026, 12, 3))

    german = entry_description(SupportedLanguage.GERMAN, catalog, template, with_kind=True)
    english = entry_description(SupportedLanguage.ENGLISH, catalog, template, with_kind=True)

    owner_de = translate(SupportedLanguage.GERMAN, f"{HEAD}.scope.personal")
    owner_en = translate(SupportedLanguage.ENGLISH, f"{HEAD}.scope.personal")
    assert german == f"👤 {owner_de} · Container · Erstellt am: 03.12.2026 · 📁 Welcome"
    assert english == f"👤 {owner_en} · Container · Created on: 2026-12-03 · 📁 Welcome"


def test_the_kind_is_told_in_the_options_only_while_the_list_has_templates_of_both_kinds() -> None:
    catalog = TemplateCatalog(1, 2, [entry(1), entry(2, kind=CONTAINER)], [])

    def descriptions(state: PickerState, kinds: tuple[PayloadKind, ...]) -> list[str | None]:
        picker = _picker(catalog, state, kinds=kinds)[0]
        return [option.description for select in _selects(picker.rows()) for option in select.options]

    both = descriptions(PickerState(), (EMBED, CONTAINER))
    personal = _text("scope.personal")
    assert sorted(d or "" for d in both) == [f"👤 {personal} · Container", f"👤 {personal} · Embed"]
    assert descriptions(PickerState(kind=EMBED), (EMBED, CONTAINER)) == [f"👤 {_text('scope.personal')}"]  # narrowed down
    assert descriptions(PickerState(), (EMBED,)) == [f"👤 {_text('scope.personal')}"]  # a screen for one kind only


def test_the_longest_description_there_can_be_stays_within_what_discord_allows() -> None:
    catalog = TemplateCatalog(1, 2, [], [Folder(3, "F" * 50, "📁", PERSONAL)])
    template = entry(1, kind=CONTAINER, scope=PERSONAL, folder=3, created=datetime(2026, 12, 3))

    for language in SupportedLanguage:
        description = entry_description(language, catalog, template, with_kind=True)

        assert description is not None
        assert len(description) <= MAX_SELECT_OPTION_DESCRIPTION
        assert (
            lt(language, "picker.created", date=format_date(language, datetime(2026, 12, 3))) in description
        )  # not cut off


def test_without_templates_there_is_one_dropdown_that_says_so() -> None:
    picker, _, _ = _picker(_catalog(0))
    (select,) = _selects(picker.rows())

    assert select.disabled and select.placeholder == _text("picker.empty")


def test_when_nothing_matches_the_dropdown_says_so() -> None:
    picker, _, _ = _picker(_catalog(3), PickerState(query="nothing like this"))
    (select,) = _selects(picker.rows())

    assert select.disabled and select.placeholder == _text("picker.none_found")


async def test_choosing_a_template_remembers_it_and_tells_who_asked() -> None:
    catalog = _catalog(3)
    state = PickerState()
    picker, on_select, _ = _picker(catalog, state)
    (select,) = _selects(picker.rows())

    interaction = await choose_value(select, catalog.entries[2].key.encode())

    assert state.selected == catalog.entries[2].key
    on_select.assert_awaited_once()
    assert (
        on_select.await_args_list[-1].args[1] is catalog.entries[2] and on_select.await_args_list[-1].args[0] is interaction
    )


async def test_a_template_that_was_deleted_meanwhile_just_shows_the_screen_again() -> None:
    picker, on_select, refresh = _picker(_catalog(2))
    (select,) = _selects(picker.rows())

    await choose_value(select, entry(99).key.encode())
    await choose_value(select, "nonsense")

    on_select.assert_not_awaited()
    refresh.assert_awaited()
    assert refresh.await_count == 2


# ------------------------------------------------------------------ folders


def test_the_folder_dropdown_is_there_once_there_are_folders_favourites_or_templates_of_the_server() -> None:
    assert not _picker(_catalog(3))[0].has_folder_row
    with_folder = _catalog(3)
    with_folder.folders.append(Folder(1, "Welcome", "📁", PERSONAL))
    assert _picker(with_folder)[0].has_folder_row
    assert _picker(_catalog(3, favourite=True))[0].has_folder_row
    assert _picker(_catalog(3, scope=SERVER))[0].has_folder_row  # there is something to tell from the templates of the user


def test_the_folder_dropdown_has_the_built_in_views_and_the_folders_of_both_owners_each_with_a_description() -> None:
    catalog = TemplateCatalog(1, 2, [entry(1, folder=2), entry(2, folder=2), entry(3, folder=1)], [])
    catalog.folders += [Folder(1, "Mine", "📁", PERSONAL), Folder(2, "Ours", "🏠", SERVER)]

    options = folder_options(LANGUAGE, catalog, 2)

    assert [option.value for option in options] == [
        filters.ALL,
        filters.FAVOURITES,
        filters.PERSONAL,
        filters.SERVER,
        filters.ALPHABETICAL,
        filters.CREATED,
        "f1",
        "f2",
    ]
    assert [option.label for option in options[:6]] == [
        _text("folders.all"),
        _text("folders.favourites"),
        _text("folders.personal"),
        _text("folders.server"),
        _text("folders.alphabetical"),
        _text("folders.created"),
    ]
    assert [str(option.emoji) for option in options[2:4]] == ["👤", "🏠"]
    assert [option.value for option in options if option.default] == ["f2"]
    assert all(option.description for option in options)  # every entry says what it shows
    assert options[6].description == _text("folders.description.folder", count=1, scope="👤 " + _text("scope.personal"))
    assert options[7].description == _text("folders.description.folder", count=2, scope="🏠 " + _text("scope.server"))
    assert options[2].description == _text("folders.description.personal")
    assert options[3].description == _text("folders.description.server")
    assert options[4].description == _text("folders.description.alphabetical")


def test_there_are_never_more_folder_entries_than_a_dropdown_holds() -> None:
    catalog = _catalog(1)
    catalog.folders += [Folder(number, f"F{number}", "📁", PERSONAL) for number in range(40)]

    assert len(folder_options(LANGUAGE, catalog, filters.ALL)) == MAX_SELECT_ITEMS


async def test_choosing_a_folder_narrows_the_list_down_and_starts_at_the_first_page() -> None:
    catalog = TemplateCatalog(
        1, 2, [entry(1, "A", folder=5), entry(2, "B"), entry(3, "C", favourite=True)], [Folder(5, "F", "📁", PERSONAL)]
    )
    state = PickerState(page=3)
    picker, _, refresh = _picker(catalog, state)
    (folder_control,) = picker.rows()[0]

    await choose_value(folder_control.item, "f5")
    assert (state.folder, state.page) == (5, 0) and refresh.await_count == 1
    assert [e.name for e in _picker(catalog, state)[0].visible] == ["A"]

    await choose_value(folder_control.item, filters.FAVOURITES)
    assert [e.name for e in _picker(catalog, state)[0].visible] == ["C"]
    await choose_value(folder_control.item, "garbage")
    assert state.folder == filters.ALL


# ------------------------------------------------------------------ pages


def test_a_list_that_fits_one_page_has_no_buttons_to_turn_it() -> None:
    picker, _, _ = _picker(_catalog(5))

    assert set(_buttons(picker.rows())) == {"tpl_search"}


async def test_the_pages_are_turned_with_two_buttons_that_stop_at_the_ends() -> None:
    state = PickerState()
    picker, _, refresh = _picker(_catalog(200), state)  # 75 per page: three pages
    buttons = _buttons(picker.rows())
    previous, following = buttons["tpl_prev"].item, buttons["tpl_next"].item
    assert isinstance(previous, Button)
    assert isinstance(following, Button)
    assert previous.disabled and not following.disabled and previous.label == "1/3"

    await following.callback(make_interaction())
    assert state.page == 1 and refresh.await_count == 1

    later = _buttons(_picker(_catalog(200), state)[0].rows())
    await later["tpl_next"].item.callback(make_interaction())
    assert state.page == 2
    last = _buttons(_picker(_catalog(200), state)[0].rows())
    assert last["tpl_next"].item.disabled and not last["tpl_prev"].item.disabled  # type: ignore[attr-defined]
    await last["tpl_prev"].item.callback(make_interaction())
    assert state.page == 1


def test_the_second_page_lists_the_following_templates() -> None:
    picker, _, _ = _picker(_catalog(100), PickerState(page=1))

    assert [len(select.options) for select in _selects(picker.rows())] == [25]
    assert _selects(picker.rows())[0].options[0].label == "T075"


def test_a_page_that_no_longer_exists_is_moved_to_the_last() -> None:
    state = PickerState(page=9)

    _picker(_catalog(100), state)

    assert state.page == 1


# ------------------------------------------------------------------ how large a page may be


def _long_catalog(count: int) -> TemplateCatalog:
    """Templates whose names are as long as a name of an option may be."""
    return TemplateCatalog(1, 2, [entry(number, f"{number:03} " + "n" * 95) for number in range(count)], [])


def _size_of(picker: TemplatePicker) -> int:
    return items_size(control.item for row in picker.rows() for control in row)


def test_long_names_make_a_page_hold_fewer_templates_than_the_rows_allow() -> None:
    catalog = _long_catalog(100)
    picker, _, _ = _picker(catalog, max_rows=6)

    assert picker.pages > 1 and picker.pages > -(-100 // picker.max_per_page)
    for page in range(picker.pages):
        picker.state.page = page
        assert _size_of(picker) <= MAX_MESSAGE_COMPONENTS_SIZE, f"page {page + 1}"


def test_every_template_is_on_one_page_and_the_ranges_name_the_templates_of_that_page() -> None:
    state = PickerState()
    picker, _, _ = _picker(_long_catalog(100), state, max_rows=6)

    reached: list[str] = []
    first = 1
    for page in range(picker.pages):
        state.page = page
        shown = _selects(picker.rows())
        reached += [option.label for select in shown for option in select.options]
        assert shown[0].placeholder == _text("picker.range", first=first, last=first + len(shown[0].options) - 1)
        first += sum(len(select.options) for select in shown)

    assert reached == [f"{number:03} " + "n" * 95 for number in range(100)]  # in order, none twice, none missing


def test_what_the_screen_shows_besides_the_dropdowns_takes_room_from_the_templates() -> None:
    catalog = _catalog(100)
    alone, _, _ = _picker(catalog, max_rows=6)
    crowded, _, _ = _picker(catalog, max_rows=6, reserved=MAX_MESSAGE_COMPONENTS_SIZE - 2000)

    assert crowded.pages > alone.pages


def test_a_page_holds_a_template_even_when_the_screen_leaves_no_room_for_it() -> None:
    picker, _, _ = _picker(_catalog(3), reserved=MAX_MESSAGE_COMPONENTS_SIZE * 2)

    assert picker.pages == 3
    for page in range(3):
        picker.state.page = page
        assert [len(select.options) for select in _selects(picker.rows())] == [1]


def test_the_page_that_is_shown_is_moved_when_the_pages_are_fewer_than_it_was() -> None:
    state = PickerState(page=9)

    picker, _, _ = _picker(_long_catalog(100), state, max_rows=6)

    assert state.page == picker.pages - 1


# ------------------------------------------------------------------ search and switches


async def test_the_search_asks_for_a_text_and_remembers_it() -> None:
    state = PickerState(page=2)
    picker, _, refresh = _picker(_catalog(3), state)
    search = _buttons(picker.rows())["tpl_search"].item
    opened = make_interaction()

    await search.callback(opened)
    modal = opened.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, SearchModal)
    put(modal, query_input=SimpleNamespace(value="  rules "))
    await modal.on_submit(make_interaction())

    assert (state.query, state.page) == ("rules", 0) and refresh.await_count == 1


def test_a_search_may_be_as_long_as_a_name_but_not_longer() -> None:
    modal = SearchModal(LANGUAGE, PickerState(), AsyncMock())

    assert modal.query_input.max_length == MAX_TEMPLATE_NAME_LENGTH  # no name is longer: nothing longer can match


async def test_an_empty_search_ends_the_search() -> None:
    state = PickerState(query="old")
    modal = SearchModal(LANGUAGE, state, AsyncMock())
    assert modal.query_input.default == "old"
    put(modal, query_input=SimpleNamespace(value="  "))

    await modal.on_submit(make_interaction())

    assert state.query == ""


def test_a_search_in_progress_is_shown_on_its_button() -> None:
    picker, _, _ = _picker(_catalog(3), PickerState(query="rules"))

    search = _buttons(picker.rows())["tpl_search"].item
    assert isinstance(search, Button)
    assert "rules" in str(search.label)


async def test_the_templates_of_the_user_and_of_the_server_are_views_of_the_folder_dropdown_not_a_button() -> None:
    catalog = TemplateCatalog(1, 2, [entry(1, scope=PERSONAL), entry(2, scope=SERVER), entry(3, scope=PERSONAL)], [])
    state = PickerState(page=2)
    picker, _, refresh = _picker(catalog, state)
    (folder_control,) = picker.rows()[0]

    assert "tpl_scope" not in _buttons(picker.rows())
    await choose_value(folder_control.item, filters.SERVER)
    assert (state.folder, state.page) == (filters.SERVER, 0) and refresh.await_count == 1
    assert [e.key.id for e in _picker(catalog, state)[0].visible] == [2]

    await choose_value(folder_control.item, filters.PERSONAL)
    assert [e.key.id for e in _picker(catalog, state)[0].visible] == [1, 3]
    folders = _picker(catalog, state)[0].rows()[0][0].item
    assert isinstance(folders, Select)
    assert [option.value for option in folders.options if option.default] == [filters.PERSONAL]


def test_a_view_that_has_no_templates_says_nothing_matches() -> None:
    picker, _, _ = _picker(_catalog(3), PickerState(folder=filters.SERVER))
    (select,) = _selects(picker.rows())

    assert select.disabled and select.placeholder == _text("picker.none_found")


def test_the_kinds_of_template_are_switched_one_after_the_other_and_start_over() -> None:
    state = PickerState(page=3)

    seen = []
    for _ in range(4):
        next_kind(state, (EMBED, CONTAINER))
        seen.append(state.kind)

    assert seen == [EMBED, CONTAINER, None, EMBED] and state.page == 0


def test_a_picker_that_hands_its_buttons_out_has_a_row_more_for_the_dropdowns() -> None:
    def picker(*, tools_row: bool, with_search: bool = True, max_rows: int = 4, folders: bool = False) -> TemplatePicker:
        catalog = _catalog(200)
        if folders:
            catalog.folders.append(Folder(1, "Welcome", "📁", PERSONAL))
        return TemplatePicker(
            LANGUAGE,
            catalog,
            PickerState(),
            kinds=(EMBED,),
            max_rows=max_rows,
            on_select=AsyncMock(),
            refresh=AsyncMock(),
            with_search=with_search,
            tools_row=tools_row,
        )

    own, handed_out = picker(tools_row=True), picker(tools_row=False)
    assert (own.dropdown_rows, handed_out.dropdown_rows) == (3, 4)
    assert len(own.rows()) == 4 and [control.name for row in handed_out.rows() for control in row] == [
        "tpl_select_0",
        "tpl_select_1",
        "tpl_select_2",
        "tpl_select_3",
    ]  # no buttons among them
    assert [control.name for control in handed_out.page_controls()] == ["tpl_prev", "tpl_next"]
    search = handed_out.search_control()
    assert search is not None
    assert search.name == "tpl_search"
    assert picker(tools_row=False, with_search=False).search_control() is None

    # the folders and one dropdown fit two rows - there is no row left for them if the picker draws its buttons as well
    assert picker(tools_row=False, max_rows=2, folders=True).has_folder_row
    assert not picker(tools_row=True, max_rows=2, folders=True).has_folder_row


def test_a_list_that_fits_one_page_has_no_buttons_to_hand_out() -> None:
    picker, _, _ = _picker(_catalog(5))

    assert picker.page_controls() == []


def test_a_screen_with_a_search_of_its_own_has_none_in_the_picker_and_no_row_without_buttons() -> None:
    picker = TemplatePicker(
        LANGUAGE,
        _catalog(5),
        PickerState(),
        kinds=(EMBED,),
        max_rows=4,
        on_select=AsyncMock(),
        refresh=AsyncMock(),
        with_search=False,
    )

    assert len(picker.rows()) == 1  # the dropdown - there is no page to turn and no owner to switch to

    paged = TemplatePicker(
        LANGUAGE,
        _catalog(200),
        PickerState(),
        kinds=(EMBED,),
        max_rows=4,
        on_select=AsyncMock(),
        refresh=AsyncMock(),
        with_search=False,
    )
    assert set(_buttons(paged.rows())) == {"tpl_prev", "tpl_next"}  # the other buttons stay
