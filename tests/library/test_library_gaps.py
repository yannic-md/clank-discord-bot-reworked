from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ui import Modal

from core.db.repositories.template_library import template_repository
from core.i18n.translator import translate
from features.misc.builder.library.core import service
from features.misc.builder.library.core.models import (
    Folder,
    LibraryEntry,
    LibraryError,
    TemplateCatalog,
    TemplateKey,
    TemplateScope,
)
from features.misc.builder.library.operations import editing, usage
from features.misc.builder.library.ui import template_screens as screens
from features.misc.builder.library.ui.dialogs.save_form import SaveFields, SaveRequest
from tests.interactive.screen_support import LANGUAGE, embed_session
from tests.library.test_library_models_and_filters import EMBED, PERSONAL, SERVER, entry
from tests.library_support import FakeLibraryDb, catalog_of, fake_guild, fake_interaction, requester
from tests.shared_support import put, reread

# ------------------------------------------------------------------ the fields of the save modal


def _catalog(*folders: Folder) -> TemplateCatalog:
    return TemplateCatalog(1, 2, [], list(folders))


def test_the_save_modal_offers_the_folders_and_the_owners_that_there_are() -> None:
    folders = (Folder(5, "Mine", "📁", PERSONAL), Folder(6, "Ours", "🏠", SERVER))
    active = entry(1, scope=SERVER, folder=6)
    fields = SaveFields(Modal(title="Save"), LANGUAGE, _catalog(*folders), may_edit_server=True, active=active)

    assert fields.folder_select is not None
    assert fields.scope_select is not None
    assert [(option.value, option.default) for option in fields.folder_select.options] == [("5", False), ("6", True)]
    assert [(option.value, option.default) for option in fields.scope_select.options] == [
        ("personal", False),
        ("server", True),
    ]


def test_without_folders_or_the_right_to_manage_the_server_the_modal_asks_for_neither() -> None:
    fields = SaveFields(Modal(title="Save"), LANGUAGE, None, may_edit_server=False, active=None)

    assert fields.folder_select is None
    assert fields.scope_select is None


def test_the_save_modal_reads_the_folder_and_the_owner_that_were_chosen() -> None:
    fields = SaveFields(
        Modal(title="Save"), LANGUAGE, _catalog(Folder(5, "Mine", "📁", PERSONAL)), may_edit_server=True, active=None
    )
    put(fields, name_input=SimpleNamespace(value=" Welcome "))
    put(fields, icon_input=SimpleNamespace(value=""))
    put(fields, folder_select=SimpleNamespace(values=["5"]))
    put(fields, scope_select=SimpleNamespace(values=["server"]))

    request = fields.read(fake_guild(emojis=[]))

    assert request == SaveRequest("Welcome", "📂", TemplateScope.SERVER, 5)


def test_a_folder_that_was_not_chosen_or_is_no_number_is_no_folder() -> None:
    fields = SaveFields(
        Modal(title="Save"), LANGUAGE, _catalog(Folder(5, "Mine", "📁", PERSONAL)), may_edit_server=False, active=None
    )
    put(fields, name_input=SimpleNamespace(value="Welcome"))
    put(fields, icon_input=SimpleNamespace(value=""))

    for values in ([], ["junk"]):
        put(fields, folder_select=SimpleNamespace(values=values))
        request = fields.read(fake_guild(emojis=[]))
        assert isinstance(request, SaveRequest)
        assert request.folder_id is None
        assert request.scope is TemplateScope.PERSONAL


# ------------------------------------------------------------------ what the screens of both builders share


@pytest.mark.usefixtures("library_db")
async def test_without_a_chosen_template_there_is_nothing_to_make_a_favourite_or_to_delete() -> None:
    session = embed_session()
    no_template = translate(LANGUAGE, "builder.errors.no_template_selected")

    assert await screens.toggle_favourite(session) == no_template
    assert (await screens.delete_chosen(session)).error == no_template
    assert screens.current_catalog(session).entries == []


async def test_a_template_that_somebody_else_deleted_is_gone_without_an_error(library_db: FakeLibraryDb) -> None:
    session = embed_session()
    template = library_db.add_embed("Welcome", user_id=session.slashcmd_author_id)
    await screens.reload_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key
    del library_db.rows[("embed", template)]

    outcome = await screens.delete_chosen(session)

    assert outcome.deleted
    assert outcome.error is None
    assert session.picker.selected is None


async def test_a_template_that_may_not_be_deleted_is_refused_with_the_reason(library_db: FakeLibraryDb) -> None:
    session = embed_session()
    library_db.add_server_embed("Ours")
    await screens.reload_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key

    outcome = await screens.delete_chosen(session)

    assert not outcome.deleted and "Missing Permission" in str(outcome.error)


async def test_the_loaded_template_is_forgotten_when_it_is_gone(library_db: FakeLibraryDb) -> None:
    session = embed_session()
    template = library_db.add_embed("Welcome", user_id=session.slashcmd_author_id)
    await screens.reload_catalog(session)
    session.active_template = catalog_of(session).entries[0]
    library_db.rows.clear()

    await screens.reload_catalog(session)

    assert reread(session.active_template) is None
    assert template


def test_the_warning_before_deleting_names_a_few_places_and_counts_the_rest() -> None:
    places = [usage.Usage(number, "m", f"r{number}", f"Place {number}") for number in range(8)]

    text = screens.usage_warning(LANGUAGE, entry(1, "Welcome"), places)

    assert "Place 4" in text and "Place 5" not in text and "`3` more places" in text


# ------------------------------------------------------------------ races


async def test_a_template_that_vanishes_while_it_is_moved_is_not_found(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = library_db.add_embed("Welcome")
    monkeypatch.setattr(template_repository, "set_folder", AsyncMock(return_value=False))
    key = TemplateKey(EMBED, template)

    assert await service.move_template(requester(), key, None) is LibraryError.NOT_FOUND


async def test_a_server_catalog_without_a_server_has_no_server_folders(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Mine")

    catalog = await service.load_catalog(requester(guild_id=0))

    assert [folder.scope for folder in catalog.folders] == [PERSONAL] and catalog.folders_of(SERVER) == []


@pytest.mark.usefixtures("library_db")
async def test_a_template_that_is_gone_when_the_builder_opens_it_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    interaction = fake_interaction()
    monkeypatch.setattr(service, "load_record", AsyncMock(return_value=LibraryError.NOT_FOUND))
    gone = LibraryEntry(TemplateKey(EMBED, 1), "Gone", "📂", PERSONAL, None)

    await editing.open_in_builder(interaction, LANGUAGE, gone)

    assert "Template Not Found" in interaction.response.send_message.await_args.args[0]


async def test_a_template_that_vanishes_while_it_is_deleted_or_copied_is_not_found(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = library_db.add_embed("Welcome")
    key = TemplateKey(EMBED, template)
    monkeypatch.setattr(template_repository, "delete_template", AsyncMock(return_value=False))
    assert await service.delete_template(requester(), key) is LibraryError.NOT_FOUND

    monkeypatch.setattr(template_repository, "get_info", AsyncMock(return_value=None))
    assert await service.duplicate_template(requester(), key) is LibraryError.NOT_FOUND
