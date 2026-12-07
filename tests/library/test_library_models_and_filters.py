from datetime import datetime

import pytest

from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters
from features.misc.builder.library.core.filters import LibraryFilter
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog, TemplateKey, TemplateScope
from features.misc.builder.library.ui.state import PickerState

EMBED, CONTAINER = PayloadKind.EMBED, PayloadKind.CONTAINER
PERSONAL, SERVER = TemplateScope.PERSONAL, TemplateScope.SERVER


def entry(
    number: int,
    name: str = "",
    *,
    kind: PayloadKind = EMBED,
    scope: TemplateScope = PERSONAL,
    folder: int | None = None,
    favourite: bool = False,
    used: datetime | None = None,
    created: datetime | None = None,
) -> LibraryEntry:
    return LibraryEntry(
        key=TemplateKey(kind, number),
        name=name or f"T{number}",
        icon="📂",
        scope=scope,
        folder_id=folder,
        favourite=favourite,
        last_used_at=used,
        created_at=created,
    )


# ------------------------------------------------------------------ keys


@pytest.mark.parametrize(("kind", "text"), [(EMBED, "e:12"), (CONTAINER, "c:7")])
def test_a_key_is_written_as_a_short_text_and_read_back(kind: PayloadKind, text: str) -> None:
    key = TemplateKey(kind, int(text[2:]))

    assert key.encode() == text and TemplateKey.decode(text) == key


@pytest.mark.parametrize("text", ["", "x:1", "e:", "e:-1", "e:1.5", "e:١٢", "text", "e:1:2"])
def test_a_text_that_is_no_key_decodes_to_nothing(text: str) -> None:
    assert TemplateKey.decode(text) is None


def test_the_catalog_finds_entries_and_folders_by_key_and_id() -> None:
    first = entry(1)
    catalog = TemplateCatalog(1, 2, [first], [])

    assert catalog.entry(first.key) is first
    assert catalog.entry(TemplateKey(EMBED, 9)) is None
    assert catalog.entry(None) is None
    assert catalog.folder(None) is None
    assert catalog.folder(3) is None
    assert not catalog.has_server_templates
    assert TemplateCatalog(1, 2, [entry(2, scope=SERVER)], []).has_server_templates


# ------------------------------------------------------------------ filters


def test_a_filter_narrows_the_templates_down_by_kind() -> None:
    entries = [entry(1), entry(2, kind=CONTAINER), entry(3, scope=SERVER)]

    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(kind=CONTAINER))] == [2]
    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter())] == [1, 2, 3]


def test_the_templates_of_the_user_and_of_the_server_are_views_of_their_own() -> None:
    entries = [entry(1, "B"), entry(2, "A", scope=SERVER), entry(3, "C", scope=SERVER, folder=4), entry(4, "D", folder=4)]

    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(folder=filters.SERVER))] == [2, 3]
    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(folder=filters.PERSONAL))] == [1, 4]
    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(CONTAINER, filters.SERVER))] == []


def test_the_built_in_views_are_all_the_favourites_a_to_z_and_the_newest_first() -> None:
    entries = [entry(1, "B"), entry(2, "A", favourite=True), entry(3, "C", folder=5)]

    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(folder=filters.FAVOURITES))] == [2]
    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(folder=5))] == [3]
    assert len(filters.select_entries(entries, LibraryFilter(folder=filters.ALL))) == 3
    # the views that are no folders show every template - and the folder a template is in does not matter
    for view in (filters.ALPHABETICAL, filters.CREATED):
        assert sorted(e.key.id for e in filters.select_entries(entries, LibraryFilter(folder=view))) == [1, 2, 3]


def test_the_alphabetical_view_is_from_a_to_z_whatever_is_a_favourite_or_was_used() -> None:
    entries = [
        entry(1, "banana", favourite=True),
        entry(2, "Apple", used=datetime(2026, 6, 1)),
        entry(3, "cherry"),
        entry(4, "Äpfel"),
    ]

    names = [e.name for e in filters.select_entries(entries, LibraryFilter(folder=filters.ALPHABETICAL))]

    assert names == ["Apple", "banana", "cherry", "Äpfel"]


def test_the_view_by_creation_date_has_the_newest_first_and_the_name_decides_between_equals() -> None:
    entries = [
        entry(1, "Old", created=datetime(2025, 1, 1)),
        entry(2, "Zeta", created=datetime(2026, 6, 1)),
        entry(3, "Alpha", created=datetime(2026, 6, 1)),
        entry(4, "Undated"),
        entry(5, "Newest", created=datetime(2026, 9, 1), favourite=True),
    ]

    names = [e.name for e in filters.select_entries(entries, LibraryFilter(folder=filters.CREATED))]

    assert names == ["Newest", "Alpha", "Zeta", "Old", "Undated"]  # a favourite is no better than another here


def test_the_name_is_the_secondary_order_of_every_other_view() -> None:
    entries = [entry(1, "b"), entry(2, "a"), entry(3, "c", favourite=True), entry(4, "d", folder=7), entry(5, "e", folder=7)]

    assert [e.name for e in filters.select_entries(entries, LibraryFilter())] == ["a", "b", "c", "d", "e"]
    assert [e.name for e in filters.select_entries(entries, LibraryFilter(folder=7))] == ["d", "e"]


def test_a_search_looks_at_names_and_ignores_case_and_the_blanks_around_it() -> None:
    entries = [entry(1, "Welcome"), entry(2, "Rules"), entry(3, "Say welcome")]

    assert [e.key.id for e in filters.select_entries(entries, LibraryFilter(query=" WELCOME "))] == [3, 1]
    assert filters.select_entries(entries, LibraryFilter(query="nope")) == []


def test_the_templates_used_last_come_first_and_a_favourite_is_no_reason_to_put_one_before_them() -> None:
    entries = [
        entry(1, "Zeta"),
        entry(2, "Alpha"),
        entry(3, "Old", used=datetime(2026, 1, 1)),
        entry(4, "Recent", used=datetime(2026, 6, 1)),
        entry(5, "Fav", favourite=True),
        entry(6, "UsedFav", used=datetime(2026, 3, 1), favourite=True),
    ]

    names = [e.name for e in filters.select_entries(entries, LibraryFilter())]

    assert names == ["Recent", "UsedFav", "Old", "Alpha", "Fav", "Zeta"]  # the ones never used by name, favourite or not


# ------------------------------------------------------------------ the state of a picker


def test_a_screen_with_one_kind_of_template_only_lists_that_kind() -> None:
    state = PickerState(kind=CONTAINER, folder=3, query="q")

    assert state.filter((EMBED,)).kind is EMBED
    assert state.filter((EMBED, CONTAINER)) == LibraryFilter(CONTAINER, 3, "q")


@pytest.mark.parametrize(
    ("folder", "value"),
    [
        ("all", "all"),
        ("favourites", "favourites"),
        ("personal", "personal"),
        ("server", "server"),
        ("alphabetical", "alphabetical"),
        ("created", "created"),
        (12, "f12"),
    ],
)
def test_a_folder_is_the_value_of_a_dropdown_option_and_back(folder: str | int, value: str) -> None:
    from features.misc.builder.library.ui.picker import folder_from_value, folder_value

    assert folder_value(folder) == value and folder_from_value(value) == folder


@pytest.mark.parametrize("value", ["", "fx", "nonsense", "f"])
def test_an_option_value_that_is_no_folder_means_all_templates(value: str) -> None:
    from features.misc.builder.library.ui.picker import folder_from_value

    assert folder_from_value(value) == filters.ALL
