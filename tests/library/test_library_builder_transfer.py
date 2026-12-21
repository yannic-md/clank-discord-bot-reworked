import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import Button, Select

from core.db.repositories.template_library.owners import NO_USER
from core.discord_api.limits import (
    MAX_EMBED_GLOBAL_TEXT,
    MAX_FOLDERS_PER_OWNER,
    MAX_MESSAGE_COMPONENTS_SIZE,
    MAX_TEMPLATES_PERSONAL,
    MAX_TEMPLATES_SERVER,
    MAX_V2_TOTAL_COMPONENTS,
    MAX_V2_TOTAL_TEXT_LENGTH,
)
from core.i18n.translator import translate
from features.misc.builder.container.views.templates import TemplatesView as ContainerTemplatesView
from features.misc.builder.embed.views.templates import TemplatesView as EmbedTemplatesView
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.ui.dialogs.modals import ImportModal
from features.misc.builder.library.ui.size import view_size
from features.misc.builder.library.ui.template_screens import reload_catalog
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    click_button,
    component_total,
    container_session,
    embed_session,
    find_button,
    make_interaction,
    shown_view,
    view_text,
)
from tests.library_support import GUILD, FakeLibraryDb, catalog_of
from tests.shared_support import put, reread

HEAD = "builder.library"
LINK: dict[str, object] = {"kind": "link", "label": "Docs", "url": "https://example.com"}


def _text(key: str, **variables: Any) -> str:
    return translate(LANGUAGE, f"{HEAD}.{key}", **variables)


@dataclass(frozen=True)
class Builder:
    """What differs between the two builders: the screen, the session, and the kind of template they list."""

    kind: PayloadKind
    session: Callable[[], Any]
    screen: Callable[..., Any]
    add: Callable[[FakeLibraryDb, str], int]


def _add_embed(database: FakeLibraryDb, title: str) -> int:
    return database.add_embed(title, content="old")


def _add_container(database: FakeLibraryDb, title: str) -> int:
    return database.add_container(title, components=[{"kind": "text_display", "content": "old"}])


EMBED = Builder(PayloadKind.EMBED, embed_session, EmbedTemplatesView, _add_embed)
CONTAINER = Builder(PayloadKind.CONTAINER, container_session, ContainerTemplatesView, _add_container)


@pytest.fixture(params=[EMBED, CONTAINER], ids=["embed", "container"])
def builder(request: pytest.FixtureRequest) -> Builder:
    """Each test runs for the embed builder and for the container builder."""
    return request.param


def _interaction() -> MagicMock:
    """The interaction of a click or a modal: it can answer with a new message, and it is in a server."""
    interaction = make_interaction()
    interaction.response.send_message = AsyncMock()
    interaction.guild = MagicMock(emojis=[])
    return interaction


async def _chosen(builder: Builder, library_db: FakeLibraryDb, title: str = "Rules") -> Any:
    """A session of the builder whose library holds one template of its kind, which the screen has chosen."""
    builder.add(library_db, title)
    session = builder.session()
    await reload_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key
    return session


def _document(kind: PayloadKind, title: str = "Imported") -> bytes:
    """The file the export of a template of this kind makes."""
    body: dict[str, object]
    if kind is PayloadKind.EMBED:
        body = {"content": "new", "embeds": [{"title": "T"}], "rows": [[LINK]]}
    else:
        body = {"components": [{"kind": "text_display", "content": "new"}]}
    document = {"format": "clank-template", "version": 1, "kind": kind.value, "name": title, "icon": "🎉", "payload": body}
    return json.dumps(document).encode()


async def _import(builder: Builder, session: Any, data: bytes) -> MagicMock:
    """Press "import" on the screen of the builder, give the modal a file and send it in: the interaction of the modal."""
    pressed = _interaction()
    await find_button(builder.screen(session), _text("buttons.import")).callback(pressed)
    modal = pressed.response.send_modal.await_args.args[0]
    assert isinstance(modal, ImportModal)

    upload = SimpleNamespace(values=[SimpleNamespace(size=len(data), read=AsyncMock(return_value=data))])
    put(modal, file_upload=upload)
    submitted = _interaction()
    await modal.on_submit(submitted)
    return submitted


def _listed(view: Any) -> list[str]:
    """The names of the templates the dropdowns of a screen list (a dropdown that says there is none is turned off)."""
    return [option.label for select in children_of(view, Select) if not select.disabled for option in select.options]


def _shown_text(view: Any) -> str:
    """All the texts of a screen of either builder: those of its embeds, or of its text displays."""
    embeds = getattr(view, "embeds", None)
    if embeds is None:
        return view_text(view)
    return "\n".join(f"{embed.title or ''}\n{embed.description or ''}" for embed in embeds)


# ------------------------------------------------------------------ the buttons


def _labels(view: Any) -> list[str]:
    """The labels of the buttons of the first row of a screen (the first four buttons are the ones of the first row)."""
    return [str(child.label) for child in view.walk_children() if isinstance(child, Button)][:4]


@pytest.mark.usefixtures("library_db")
async def test_import_is_only_there_while_no_template_is_chosen(builder: Builder) -> None:
    session = builder.session()
    await reload_catalog(session)

    labels = _labels(builder.screen(session))

    assert labels[3:] == [_text("buttons.import")] and _text("buttons.export") not in labels
    assert find_button(builder.screen(session), _text("buttons.import")).disabled is False


async def test_export_is_only_there_once_a_template_is_chosen(builder: Builder, library_db: FakeLibraryDb) -> None:
    session = await _chosen(builder, library_db)

    labels = _labels(builder.screen(session))

    assert labels[3:] == [_text("buttons.export")] and _text("buttons.import") not in labels
    assert find_button(builder.screen(session), _text("buttons.export")).disabled is False


# ------------------------------------------------------------------ export


async def test_a_chosen_template_is_exported_as_a_file_to_the_member_only(
    builder: Builder, library_db: FakeLibraryDb
) -> None:
    session = await _chosen(builder, library_db)
    interaction = _interaction()

    await find_button(builder.screen(session), _text("buttons.export")).callback(interaction)

    sent = interaction.response.send_message.await_args
    assert sent.args[0] == _text("export.done", name="Rules")
    assert sent.kwargs["ephemeral"] is True and sent.kwargs["file"].filename == "Rules.json"
    document = json.loads(sent.kwargs["file"].fp.read())
    assert document["format"] == "clank-template" and document["kind"] == builder.kind.value and document["name"] == "Rules"
    interaction.response.edit_message.assert_not_awaited()  # the screen stays as it is - the file is a message of its own


async def test_a_template_that_is_gone_is_told_and_forgotten_instead_of_exported(
    builder: Builder, library_db: FakeLibraryDb
) -> None:
    session = await _chosen(builder, library_db)
    library_db.rows.clear()  # deleted somewhere else
    interaction = _interaction()

    await find_button(builder.screen(session), _text("buttons.export")).callback(interaction)

    interaction.response.send_message.assert_not_awaited()
    assert "Template Not Found" in _shown_text(shown_view(interaction))
    assert reread(session.picker.selected) is None and catalog_of(session).entries == []


async def test_a_click_on_export_without_a_chosen_template_says_so(builder: Builder, library_db: FakeLibraryDb) -> None:
    session = await _chosen(builder, library_db)
    stale = find_button(builder.screen(session), _text("buttons.export"))  # the screen was built while one was chosen ...
    session.picker.selected = None  # ... and it is not any more
    interaction = _interaction()

    await stale.callback(interaction)

    interaction.response.send_message.assert_not_awaited()
    assert translate(LANGUAGE, "builder.errors.no_template_selected") in _shown_text(shown_view(interaction))


# ------------------------------------------------------------------ import


@pytest.mark.usefixtures("library_db")
async def test_import_asks_for_a_file_in_the_modal_of_the_library(builder: Builder) -> None:
    session = builder.session()
    await reload_catalog(session)
    interaction = _interaction()

    await find_button(builder.screen(session), _text("buttons.import")).callback(interaction)

    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, ImportModal) and modal.listed is builder.kind
    assert modal.title == _text("modals.import.title")


async def test_an_imported_template_is_saved_and_the_screen_lists_it(builder: Builder, library_db: FakeLibraryDb) -> None:
    session = builder.session()
    await reload_catalog(session)

    submitted = await _import(builder, session, _document(builder.kind))

    (row,) = library_db.rows.values()
    assert row["name"] == "Imported"
    view = shown_view(submitted)
    assert isinstance(view, type(builder.screen(session)))
    assert _text("import.done", name="Imported") in _shown_text(view)
    assert _listed(view) == ["Imported"]  # the screen was told about the new template
    assert "ℹ️" not in _shown_text(view)  # it is a template this builder lists: nothing more to say


async def test_a_template_of_the_other_kind_is_saved_too_and_the_screen_says_where_to_find_it(
    builder: Builder, library_db: FakeLibraryDb
) -> None:
    other = PayloadKind.CONTAINER if builder.kind is PayloadKind.EMBED else PayloadKind.EMBED
    session = builder.session()
    await reload_catalog(session)

    submitted = await _import(builder, session, _document(other))

    (key, _) = next(iter(library_db.rows.items()))
    assert key[0] == other.value  # saved - as what it is
    view = shown_view(submitted)
    assert _text("import.other_kind", kind=_text(f"kind.{other.value}")) in _shown_text(view)
    assert _listed(view) == []  # this builder does not list it


@pytest.mark.parametrize(
    ("data", "expected"),
    [(b"nonsense", "Invalid File"), (b"x" * (512 * 1024 + 1), "File Too Large")],
)
async def test_a_file_that_cannot_be_used_is_told_on_the_screen(
    builder: Builder, library_db: FakeLibraryDb, data: bytes, expected: str
) -> None:
    session = builder.session()
    await reload_catalog(session)

    submitted = await _import(builder, session, data)

    assert expected in _shown_text(shown_view(submitted)) and library_db.rows == {}
    assert isinstance(shown_view(submitted), type(builder.screen(session)))  # the screen is shown again


async def test_an_import_under_a_name_the_member_has_asks_before_it_replaces(
    builder: Builder, library_db: FakeLibraryDb
) -> None:
    builder.add(library_db, "imported")  # names are not told apart by case
    before = copy.deepcopy(library_db.rows)
    session = builder.session()
    await reload_catalog(session)

    submitted = await _import(builder, session, _document(builder.kind))

    question = shown_view(submitted)
    assert _text("overwrite.ask", name="Imported") in _shown_text(question)
    assert library_db.rows == before  # nothing is replaced before the answer
    answered = await click_button(question, _text("overwrite.confirm"))

    assert library_db.rows != before and len(library_db.rows) == 1  # the template of the file took the place of the old one
    assert isinstance(shown_view(answered), type(builder.screen(session)))
    assert _text("import.done", name="Imported") in _shown_text(shown_view(answered))


async def test_the_template_stays_as_it_is_when_the_question_is_answered_with_cancel(
    builder: Builder, library_db: FakeLibraryDb
) -> None:
    builder.add(library_db, "Imported")
    before = copy.deepcopy(library_db.rows)
    session = builder.session()
    await reload_catalog(session)
    question = shown_view(await _import(builder, session, _document(builder.kind)))

    answered = await click_button(question, _text("overwrite.cancel"))

    assert library_db.rows == before
    assert isinstance(shown_view(answered), type(builder.screen(session)))  # back at the list
    assert _text("import.done", name="Imported") not in _shown_text(shown_view(answered))


# ------------------------------------------------------------------ the fullest library on these screens

LONG = "n" * 80


@pytest.fixture
def full_library(library_db: FakeLibraryDb) -> FakeLibraryDb:
    """A library with as many templates and folders as there may be (of both kinds), with names as long as they may be."""
    mine = [library_db.add_folder(f"Mine {number}" + "x" * 40) for number in range(MAX_FOLDERS_PER_OWNER)]
    for number in range(MAX_TEMPLATES_PERSONAL // 2):
        library_db.add_embed(f"Mine {number:03} {LONG}", folder_id=mine[number % len(mine)])
        library_db.add_container(f"Mine {number:03} {LONG}", folder_id=mine[number % len(mine)])
    for number in range(MAX_TEMPLATES_SERVER // 2):
        library_db.add_server_embed(f"Ours {number:03} {LONG}")
        library_db.add_container(f"Ours {number:03} {LONG}", user_id=NO_USER, guild_id=GUILD)
    return library_db


@pytest.mark.usefixtures("full_library")
@pytest.mark.parametrize("chosen", [False, True])
async def test_no_page_of_the_fullest_screen_is_larger_than_discord_takes(builder: Builder, chosen: bool) -> None:
    """The import or the export is one button more in the first row: what the pages leave room for is counted with it."""
    session = builder.session()
    catalog = await reload_catalog(session)
    if chosen:
        session.picker.selected = next(entry.key for entry in catalog.entries if entry.kind is builder.kind)
    pages = builder.screen(session).picker.pages
    assert pages > 1  # with names of this length not everything fits one page

    for page in range(pages):
        session.picker.page = page
        view = builder.screen(session, error="e" * 300, warning="w" * 300)

        assert view_size(view) <= MAX_MESSAGE_COMPONENTS_SIZE, f"page {page + 1} of {pages}"
        assert component_total(view) <= MAX_V2_TOTAL_COMPONENTS
        assert len(_shown_text(view)) <= max(MAX_V2_TOTAL_TEXT_LENGTH, MAX_EMBED_GLOBAL_TEXT)  # the more of the two it has
