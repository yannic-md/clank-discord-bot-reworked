from unittest.mock import AsyncMock

import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters, service
from features.misc.builder.library.core.messages import error_text
from features.misc.builder.library.core.models import Folder, LibraryError, TemplateCatalog, TemplateScope
from features.misc.builder.library.operations import snapshots
from features.misc.builder.library.ui.picker import TemplatePicker, folder_options
from features.misc.builder.library.ui.state import PickerState
from tests.interactive.screen_support import LANGUAGE
from tests.library.test_library_models_and_filters import EMBED, PERSONAL, SERVER, entry
from tests.library_support import FakeLibraryDb, requester

SERVER_SCOPE = TemplateScope.SERVER


# ------------------------------------------------------------------ the catalog


def test_a_catalog_can_be_narrowed_down_to_the_templates_and_folders_of_one_owner() -> None:
    catalog = TemplateCatalog(
        1,
        2,
        [entry(1, scope=PERSONAL), entry(2, scope=SERVER), entry(3, scope=SERVER, folder=8)],
        [Folder(7, "Mine", "📁", PERSONAL), Folder(8, "Ours", "🏠", SERVER)],
    )

    ours = catalog.only(SERVER)

    assert [e.key.id for e in ours.entries] == [2, 3] and [f.id for f in ours.folders] == [8]
    assert (ours.user_id, ours.guild_id) == (1, 2)
    assert [e.key.id for e in catalog.entries] == [1, 2, 3]  # the catalog it was made from is as it was
    assert catalog.only(PERSONAL).entries == [catalog.entries[0]] and [f.id for f in catalog.only(PERSONAL).folders] == [7]


# ------------------------------------------------------------------ the snapshot


async def test_a_module_gets_the_snapshot_of_a_template_of_the_server(library_db: FakeLibraryDb) -> None:
    ours = library_db.add_server_embed("Ours", content="Hi")
    catalog = await service.load_catalog(requester())
    (entry_of_server,) = catalog.entries

    payload = await snapshots.take_server_snapshot(requester(), entry_of_server)

    assert not isinstance(payload, LibraryError)
    assert (payload.kind, payload.template_id, payload.template_name, payload.text) == (
        PayloadKind.EMBED,
        ours,
        "Ours",
        "Hi",
    )
    assert payload == await snapshots.take_snapshot(requester(), entry_of_server)  # the snapshot is the same as ever


async def test_a_module_gets_nothing_of_what_the_user_keeps_for_themselves(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    library_db.add_embed("Mine")
    library_db.add_container("Mine too")
    catalog = await service.load_catalog(requester())
    loaded = AsyncMock()

    with monkeypatch.context() as patch:
        patch.setattr(service, "load_record", loaded)
        for personal in catalog.entries:
            assert await snapshots.take_server_snapshot(requester(), personal) is LibraryError.SERVER_ONLY
            assert personal.scope is TemplateScope.PERSONAL
    loaded.assert_not_awaited()  # it is not even looked at

    # - while the library itself still takes a snapshot of them, to show or send them
    assert not isinstance(await snapshots.take_snapshot(requester(), catalog.entries[0]), LibraryError)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_refusal_is_told_in_every_language(language: SupportedLanguage) -> None:
    text = error_text(language, LibraryError.SERVER_ONLY)

    assert text and "{" not in text and "errors." not in text


# ------------------------------------------------------------------ the picker


def _picker(catalog: TemplateCatalog, *, with_owners: bool) -> TemplatePicker:
    return TemplatePicker(
        LANGUAGE,
        catalog,
        PickerState(),
        kinds=(EMBED,),
        max_rows=4,
        on_select=AsyncMock(),
        refresh=AsyncMock(),
        with_owners=with_owners,
    )


def test_a_list_of_one_owners_templates_has_no_dropdown_of_folders_just_for_telling_the_owners_apart() -> None:
    catalog = TemplateCatalog(1, 2, [entry(1, scope=SERVER)], [])

    assert _picker(catalog, with_owners=True).has_folder_row  # there is a template of the server to tell from the others
    assert not _picker(catalog, with_owners=False).has_folder_row  # all of them are


def test_the_views_of_the_owners_are_left_out_where_there_is_one_owner() -> None:
    catalog = TemplateCatalog(1, 2, [entry(1, scope=SERVER)], [Folder(8, "Ours", "🏠", SERVER)])

    with_owners = [option.value for option in folder_options(LANGUAGE, catalog, filters.ALL)]
    without = [option.value for option in folder_options(LANGUAGE, catalog, filters.ALL, with_owners=False)]

    assert filters.PERSONAL in with_owners and filters.SERVER in with_owners
    assert without == [filters.ALL, filters.FAVOURITES, filters.ALPHABETICAL, filters.CREATED, "f8"]
