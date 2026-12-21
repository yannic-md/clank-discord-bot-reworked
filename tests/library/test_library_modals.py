import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ForumChannel, HTTPException, Permissions
from discord.ui import Modal, TextDisplay

from core.discord_api.limits import MAX_IMPORT_BYTES, MAX_MODAL_TITLE
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.models import Folder, LibraryError, TemplateCatalog, TemplateScope
from features.misc.builder.library.ui.dialogs import modals
from features.misc.builder.library.ui.session import LibrarySession
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import LANGUAGE
from tests.library_support import GUILD, SENT_MESSAGE_URL, USER, FakeLibraryDb, fake_channel, fake_interaction
from tests.shared_support import stub

HEAD = "builder.library"
LINK: dict[str, object] = {"kind": "link", "label": "Docs", "url": "https://example.com"}
BUTTON: dict[str, object] = {"kind": "button", "label": "Click", "style": "primary", "config": {"actions": []}}


def _text(key: str, **variables: Any) -> str:
    return translate(LANGUAGE, f"{HEAD}.{key}", **variables)


# The stand-ins for what somebody typed or chose are typed `Any`: they are no input and no dropdown to a type checker, and
# they are put where an input or a dropdown is.
def _value(value: str) -> Any:
    """What somebody typed into a text input."""
    return SimpleNamespace(value=value)


def _chosen(*values: str) -> Any:
    """What somebody chose in a dropdown."""
    return SimpleNamespace(values=list(values))


def _upload(*attachments: Any) -> Any:
    """What somebody uploaded."""
    return SimpleNamespace(values=list(attachments))


def _channels(resolve: Callable[[], Any]) -> Any:
    """The channel somebody picked: `resolve` gives it."""
    return SimpleNamespace(values=[SimpleNamespace(resolve=resolve)])


def _catalog(session: LibrarySession) -> TemplateCatalog:
    """The templates the session has loaded."""
    assert session.catalog is not None
    return session.catalog


def _text_of(modal: Modal) -> str:
    """What the text at the top of a modal says."""
    shown = modal.children[0]
    assert isinstance(shown, TextDisplay)
    return shown.content


async def _session(*, manage_guild: bool = False) -> LibrarySession:
    interaction = fake_interaction(manage_guild=manage_guild)
    session = LibrarySession(
        language=LANGUAGE,
        guild_id=GUILD,
        slashcmd_author_id=USER,
        slashcmd_author=interaction.user,
        slashcmd_channel=interaction.channel,
    )
    await load_catalog(session)
    return session


async def _entry(session: LibrarySession, index: int = 0) -> Any:
    assert session.catalog is not None
    return session.catalog.entries[index]


def _result(after: AsyncMock) -> tuple[str | None, str | None]:
    """What the modal told the screen: the notice and the error."""
    return after.await_args_list[-1].args[1], after.await_args_list[-1].args[2]


# ------------------------------------------------------------------ every modal is made for Discord


async def test_every_modal_fits_what_discord_allows(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    library_db.add_folder("Folder")
    session = await _session(manage_guild=True)
    entry, folder, after = await _entry(session), _catalog(session).folders[0], stub()

    built: list[Modal] = [
        modals.DuplicateModal(session, after, entry),
        modals.EditModal(session, after, entry),
        modals.SendModal(session, after, entry),
        modals.DeleteModal(session, after, entry, "A warning"),
        modals.NewFolderModal(session, after),
        modals.RenameFolderModal(session, after, folder),
        modals.DeleteFolderModal(session, after, folder),
        modals.ImportModal(session, after),
    ]
    for modal in built:
        assert 0 < len(modal.title) <= MAX_MODAL_TITLE and "builder." not in modal.title
        assert 1 <= len(modal.children) <= 5
        assert modal.to_components()  # Discord's form of it can be made
        for child in modal.children:
            label = getattr(child, "text", "")
            assert "builder." not in label and len(label) <= 45


# ------------------------------------------------------------------ copying


async def test_a_template_is_copied_under_the_name_that_was_typed(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session()
    after = stub()
    modal = modals.DuplicateModal(session, after, await _entry(session))
    assert modal.name_input.default == f"Welcome ({_text('done.copy_suffix')})"
    assert modal.scope_select is None
    modal.name_input = _value("Another")

    await modal.on_submit(fake_interaction())

    assert _result(after) == (_text("done.duplicated", name="Welcome"), None)
    assert sorted(row["name"] for row in library_db.rows.values()) == ["Another", "Welcome"]


async def test_a_copy_for_the_server_is_offered_to_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session(manage_guild=True)
    after = stub()
    modal = modals.DuplicateModal(session, after, await _entry(session))
    assert modal.scope_select is not None
    modal.scope_select = _chosen("server")

    await modal.on_submit(fake_interaction())

    assert any(row["guild_id"] == GUILD for row in library_db.rows.values())


async def test_a_copy_with_a_name_that_is_taken_or_empty_is_refused(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session()
    for name, expected in (("welcome", "Name Taken"), ("  ", "Invalid Name")):
        after = stub()
        modal = modals.DuplicateModal(session, after, await _entry(session))
        modal.name_input = _value(name)

        await modal.on_submit(fake_interaction())

        assert expected in str(_result(after)[1]) and len(library_db.rows) == 1


async def test_a_long_name_is_cut_so_that_the_copy_fits(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("W" * 100)
    session = await _session()

    modal = modals.DuplicateModal(session, stub(), await _entry(session))

    default = modal.name_input.default
    assert default is not None
    assert len(default) <= 100


# ------------------------------------------------------------------ details


async def test_the_details_start_with_what_the_template_has(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome")
    library_db.add_folder("Ours", user_id=0, guild_id=GUILD)  # not offered to a personal template
    library_db.add_embed("Welcome", folder_id=folder)
    session = await _session()

    modal = modals.EditModal(session, stub(), await _entry(session))

    assert modal.name_input.default == "Welcome"
    assert modal.folder_select is not None
    assert [(option.value, option.default) for option in modal.folder_select.options] == [
        ("none", False),
        (str(folder), True),
    ]


async def test_without_folders_the_details_ask_for_no_folder(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session()

    modal = modals.EditModal(session, stub(), await _entry(session))

    assert modal.folder_select is None


async def test_the_name_and_the_folder_are_changed_together(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome")
    template = library_db.add_embed("Old")
    session = await _session()
    after = stub()
    modal = modals.EditModal(session, after, await _entry(session))
    modal.name_input = _value(" New ")
    modal.folder_select = _chosen(str(folder))

    await modal.on_submit(fake_interaction())

    row = library_db.rows[("embed", template)]
    assert (row["name"], row["folder_id"]) == ("New", folder)
    assert _result(after) == (_text("done.updated", name="New"), None)


async def test_a_template_is_moved_out_of_its_folder_by_choosing_unsorted(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome")
    template = library_db.add_embed("Welcome", folder_id=folder)
    session = await _session()
    modal = modals.EditModal(session, stub(), await _entry(session))
    modal.folder_select = _chosen("none")

    await modal.on_submit(fake_interaction())

    assert library_db.rows[("embed", template)]["folder_id"] is None


async def test_what_did_not_change_is_not_touched(library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch) -> None:
    from features.misc.builder.library.core import service

    folder = library_db.add_folder("Welcome")
    library_db.add_embed("Welcome", folder_id=folder)
    session = await _session()
    after = stub()
    modal = modals.EditModal(session, after, await _entry(session))
    changes = [AsyncMock(), AsyncMock()]
    for name, mock in zip(("rename_template", "move_template"), changes, strict=True):
        monkeypatch.setattr(service, name, mock)
    modal.folder_select = _chosen(str(folder))

    await modal.on_submit(fake_interaction())

    assert all(mock.await_count == 0 for mock in changes)
    assert _result(after)[1] is None


async def test_a_modal_without_a_choice_of_folder_leaves_the_folder(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome")
    template = library_db.add_embed("Welcome", folder_id=folder)
    session = await _session()
    modal = modals.EditModal(session, stub(), await _entry(session))
    modal.folder_select = _chosen()

    await modal.on_submit(fake_interaction())

    assert library_db.rows[("embed", template)]["folder_id"] == folder


async def test_the_folder_is_not_changed_when_the_name_is_refused(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome")
    library_db.add_embed("Taken")
    template = library_db.add_embed("Old")
    session = await _session()
    after = stub()
    modal = modals.EditModal(session, after, next(e for e in _catalog(session).entries if e.name == "Old"))
    modal.name_input = _value("Taken")
    modal.folder_select = _chosen(str(folder))

    await modal.on_submit(fake_interaction())

    row = library_db.rows[("embed", template)]
    assert "Name Taken" in str(_result(after)[1]) and (row["name"], row["folder_id"]) == ("Old", None)


# ------------------------------------------------------------------ sending


async def _sending(
    library_db: FakeLibraryDb, channel: Any = None, **template: Any
) -> tuple[modals.SendModal, AsyncMock, Any]:
    library_db.add_embed("Welcome", content="Hi {user.name}", rows=[[LINK]], **template)
    session = await _session()
    after = stub()
    modal = modals.SendModal(session, after, await _entry(session))
    target = channel or fake_channel()
    modal.channel_select = _channels(lambda: target)
    return modal, after, target


async def test_a_template_is_sent_to_the_chosen_channel_as_it_is(library_db: FakeLibraryDb) -> None:
    modal, after, target = await _sending(library_db)

    await modal.on_submit(fake_interaction())

    sent = target.send.await_args.kwargs
    assert sent["content"] == "Hi {user.name}" and sent["view"].children[0].url == "https://example.com"
    assert _result(after) == (_text("send.done", name="Welcome", channel="<#7>", jump_url=SENT_MESSAGE_URL), None)
    assert (USER, "embed", modal.entry.key.id) in library_db.states


async def test_the_channel_the_screen_was_opened_in_is_where_the_template_goes_by_default(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session()

    modal = modals.SendModal(session, stub(), await _entry(session))

    assert [value.id for value in modal.channel_select.default_values] == [7]


async def test_a_container_template_is_sent_as_a_layout(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Rules", components=[{"kind": "text_display", "content": "Hi {user}"}])
    session = await _session()
    modal = modals.SendModal(session, stub(), await _entry(session))
    target = fake_channel()
    modal.channel_select = _channels(lambda: target)

    await modal.on_submit(fake_interaction())

    view = target.send.await_args.kwargs["view"]
    assert "Hi {user}" in [child.content for child in view.walk_children() if hasattr(child, "content")]


async def test_nothing_is_sent_where_the_member_may_not_write(library_db: FakeLibraryDb) -> None:
    target = fake_channel()
    target.permissions_for = lambda member: Permissions(view_channel=True, send_messages=False)
    modal, after, _ = await _sending(library_db, target)

    await modal.on_submit(fake_interaction())

    target.send.assert_not_awaited()
    assert "No Access" in str(_result(after)[1])


async def test_nothing_is_sent_to_a_channel_that_takes_no_messages(library_db: FakeLibraryDb) -> None:
    forum = MagicMock(spec=ForumChannel)
    forum.mention = "<#9>"
    forum.permissions_for = lambda member: Permissions(view_channel=True, send_messages=True)
    modal, after, _ = await _sending(library_db, forum)

    await modal.on_submit(fake_interaction())

    assert "No Access" in str(_result(after)[1])


async def test_a_template_with_buttons_that_run_actions_is_not_sent_from_here(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome", rows=[[LINK, BUTTON]])
    session = await _session()
    after = stub()
    modal = modals.SendModal(session, after, await _entry(session))
    modal.channel_select = _channels(fake_channel)

    await modal.on_submit(fake_interaction())

    assert "Buttons With Actions" in str(_result(after)[1])


async def test_a_message_that_discord_refuses_is_told_and_not_counted_as_used(library_db: FakeLibraryDb) -> None:
    target = fake_channel()
    target.send = AsyncMock(side_effect=HTTPException(SimpleNamespace(status=403, reason="Forbidden"), "no"))
    modal, after, _ = await _sending(library_db, target)

    await modal.on_submit(fake_interaction())

    assert "Not Sent" in str(_result(after)[1]) and library_db.states == {}


async def test_a_template_that_has_nothing_to_send_is_told(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Empty", components=[])
    session = await _session()
    after = stub()
    modal = modals.SendModal(session, after, await _entry(session))
    modal.channel_select = _channels(fake_channel)

    await modal.on_submit(fake_interaction())

    assert "Empty Template" in str(_result(after)[1])


async def test_a_template_that_is_gone_when_it_is_sent_is_told(library_db: FakeLibraryDb) -> None:
    modal, after, target = await _sending(library_db)
    library_db.rows.clear()

    await modal.on_submit(fake_interaction())

    assert "Template Not Found" in str(_result(after)[1]) and target.send.await_count == 0


# ------------------------------------------------------------------ deleting


async def test_a_template_is_deleted_and_no_longer_chosen(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = await _session()
    entry = await _entry(session)
    session.picker.selected = entry.key
    after = stub()
    modal = modals.DeleteModal(session, after, entry, "Used in two places")
    assert "Used in two places" in _text_of(modal) and "Welcome" in _text_of(modal)

    await modal.on_submit(fake_interaction())

    assert library_db.rows == {}
    assert session.picker.selected is None
    assert _result(after) == (_text("done.deleted", name="Welcome"), None)


async def test_a_template_that_may_not_be_deleted_is_told(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Ours")
    session = await _session()
    after = stub()
    modal = modals.DeleteModal(session, after, await _entry(session), "")
    assert _text_of(modal).count("\n\n") == 0  # no warning, no gap

    await modal.on_submit(fake_interaction())

    assert "Missing Permission" in str(_result(after)[1]) and len(library_db.rows) == 1


async def test_deleting_another_template_keeps_the_chosen_one(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("One")
    library_db.add_embed("Two")
    session = await _session()
    session.picker.selected = (await _entry(session, 1)).key

    await modals.DeleteModal(session, stub(), await _entry(session, 0), "").on_submit(fake_interaction())

    assert session.picker.selected is not None


# ------------------------------------------------------------------ folders


async def test_a_folder_is_created_with_a_default_or_a_chosen_emoji(library_db: FakeLibraryDb) -> None:
    session = await _session()
    after = stub()
    modal = modals.NewFolderModal(session, after)
    assert modal.scope_select is None
    modal.name_input, modal.emoji_input = _value(" Welcome "), _value("")
    await modal.on_submit(fake_interaction())
    modal.name_input, modal.emoji_input = _value("Rules"), _value("🎉")
    await modal.on_submit(fake_interaction())

    assert sorted((f.name, f.emoji) for f in library_db.folders.values()) == [("Rules", "🎉"), ("Welcome", "📁")]
    assert _result(after) == (_text("done.folder_created", name="Rules"), None)


@pytest.mark.parametrize(("language", "placeholder"), [("de", "Mein toller Ordner.."), ("en", "my awesome folder..")])
@pytest.mark.usefixtures("library_db")
async def test_the_new_folder_modal_shows_an_example_name_that_renaming_does_not_need(
    language: str, placeholder: str
) -> None:
    session = await _session()
    session.language = SupportedLanguage(language)
    folder = Folder(1, "Welcome", "📁", TemplateScope.PERSONAL)

    assert modals.NewFolderModal(session, stub()).name_input.placeholder == placeholder
    assert modals.RenameFolderModal(session, stub(), folder).name_input.placeholder is None  # it has the name to start from


async def test_a_folder_for_the_server_is_offered_to_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    session = await _session(manage_guild=True)
    modal = modals.NewFolderModal(session, stub())
    assert modal.scope_select is not None
    modal.name_input, modal.emoji_input = _value("Ours"), _value("")
    modal.scope_select = _chosen("server")

    await modal.on_submit(fake_interaction())

    (folder,) = library_db.folders.values()
    assert (folder.user_id, folder.guild_id) == (0, GUILD)


async def test_a_folder_that_is_refused_or_has_a_bad_emoji_is_told(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Taken")
    session = await _session()
    after = stub()
    modal = modals.NewFolderModal(session, after)

    modal.name_input, modal.emoji_input = _value("taken"), _value("")
    await modal.on_submit(fake_interaction())
    assert "Folder Name Taken" in str(_result(after)[1])

    modal.name_input, modal.emoji_input = _value("New"), _value("nope")
    await modal.on_submit(fake_interaction())
    assert "Invalid Emoji" in str(_result(after)[1]) and len(library_db.folders) == 1


async def test_a_folder_is_renamed_and_keeps_its_emoji_if_none_is_typed(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Welcome", emoji="🎉")
    session = await _session()
    folder = _catalog(session).folders[0]
    after = stub()
    modal = modals.RenameFolderModal(session, after, folder)
    assert (modal.name_input.default, modal.emoji_input.default) == ("Welcome", "🎉")

    modal.name_input, modal.emoji_input = _value("Rules"), _value("")
    await modal.on_submit(fake_interaction())
    assert (library_db.folders[folder_id].name, library_db.folders[folder_id].emoji) == ("Rules", "🎉")
    assert _result(after) == (_text("done.folder_renamed", name="Rules"), None)

    modal.emoji_input = _value("📚")
    await modal.on_submit(fake_interaction())
    assert library_db.folders[folder_id].emoji == "📚"

    modal.emoji_input = _value("nope")
    await modal.on_submit(fake_interaction())
    assert "Invalid Emoji" in str(_result(after)[1])


async def test_a_folder_is_deleted_and_the_screen_shows_all_templates_again(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Welcome")
    template = library_db.add_embed("A", folder_id=folder_id)
    session = await _session()
    session.picker.folder = folder_id
    after = stub()
    modal = modals.DeleteFolderModal(session, after, _catalog(session).folders[0])
    assert "Welcome" in _text_of(modal)

    await modal.on_submit(fake_interaction())

    assert library_db.folders == {}
    assert library_db.rows[("embed", template)]["folder_id"] is None
    folder: object = session.picker.folder  # a folder before - the first of the views now
    assert folder == "all" and _result(after) == (_text("done.folder_deleted", name="Welcome"), None)


async def test_deleting_a_folder_the_screen_does_not_show_leaves_the_filter(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Welcome")
    other = library_db.add_folder("Other")
    session = await _session()
    session.picker.folder = other
    folder = next(f for f in _catalog(session).folders if f.id == folder_id)

    await modals.DeleteFolderModal(session, stub(), folder).on_submit(fake_interaction())

    assert session.picker.folder == other


# ------------------------------------------------------------------ importing


def _file(data: bytes, *, size: int | None = None) -> Any:
    return SimpleNamespace(size=len(data) if size is None else size, read=AsyncMock(return_value=data))


def _document(**payload: Any) -> bytes:
    document = {"format": "clank-template", "version": 1, "kind": "embed", "name": "Imported", "icon": "🎉"}
    return json.dumps(
        {**document, "payload": payload or {"content": "x", "embeds": [{"title": "T"}], "rows": [[LINK, BUTTON]]}}
    ).encode()


async def _import(attachment: Any, *, manage_guild: bool = False, scope: str | None = None) -> AsyncMock:
    session = await _session(manage_guild=manage_guild)
    after = stub()
    modal = modals.ImportModal(session, after)
    modal.file_upload = _upload(attachment)
    if scope is not None:
        modal.scope_select = _chosen(scope)
    await modal.on_submit(fake_interaction())
    return after


async def test_a_template_is_imported_without_its_buttons_that_run_actions(library_db: FakeLibraryDb) -> None:
    after = await _import(_file(_document()))

    (row,) = library_db.rows.values()
    assert row["name"] == "Imported" and [i["kind"] for r in row["rows"] for i in r] == ["link"]
    notice = str(_result(after)[0])
    assert _text("import.done", name="Imported") in notice and "`1` button" in notice


async def test_an_import_for_the_server_is_offered_to_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    await _import(_file(_document()), manage_guild=True, scope="server")

    (row,) = library_db.rows.values()
    assert (row["user_id"], row["guild_id"]) == (0, GUILD)


async def test_an_import_says_how_much_of_the_file_was_unusable(library_db: FakeLibraryDb) -> None:
    data = _document(content="x", embeds=[{"title": "Fine"}, "junk"], rows=[])

    after = await _import(_file(data))

    assert "`1` unusable part" in str(_result(after)[0])


@pytest.mark.parametrize(
    ("attachment", "expected"),
    [
        (_file(b"nonsense"), "Invalid File"),
        (_file(b"", size=MAX_IMPORT_BYTES + 1), "File Too Large"),
        (
            SimpleNamespace(
                size=10, read=AsyncMock(side_effect=HTTPException(SimpleNamespace(status=404, reason="x"), "gone"))
            ),
            "Invalid File",
        ),
    ],
)
async def test_a_file_that_cannot_be_used_is_refused(library_db: FakeLibraryDb, attachment: Any, expected: str) -> None:
    after = await _import(attachment)

    assert expected in str(_result(after)[1]) and library_db.rows == {}


async def test_an_import_that_arrives_without_a_file_is_refused(library_db: FakeLibraryDb) -> None:
    session = await _session()
    after = stub()
    modal = modals.ImportModal(session, after)
    modal.file_upload = _upload()  # nothing was uploaded

    await modal.on_submit(fake_interaction())

    assert "Invalid File" in str(_result(after)[1]) and library_db.rows == {}


async def _asked(*, manage_guild: bool = False, scope: str | None = None) -> AsyncMock:
    """Import the file of `_document` and give back the screen's `after` - which is asked before something is replaced."""
    session = await _session(manage_guild=manage_guild)
    after = stub()
    modal = modals.ImportModal(session, after)
    modal.file_upload = _upload(_file(_document()))
    if scope is not None:
        modal.scope_select = _chosen(scope)
    await modal.on_submit(fake_interaction())
    return after


async def test_an_import_under_a_name_the_owner_has_asks_before_it_replaces(library_db: FakeLibraryDb) -> None:
    existing = library_db.add_embed("imported", content="old")  # names are not told apart by case

    after = await _asked()

    after.ask.assert_awaited_once()
    name, replace = after.ask.await_args_list[-1].args[1:]
    assert name == "Imported"
    after.assert_not_awaited()  # the screen is not shown again - the question is
    assert library_db.rows[("embed", existing)]["content"] == "old"  # nothing is replaced before the answer

    answer, show = fake_interaction(), AsyncMock()
    await replace(answer, show)

    (row,) = library_db.rows.values()
    assert row["content"] == "x"  # the template of the file took the place of the old one
    assert _text("import.done", name="Imported") in str(show.await_args_list[-1].args[1])
    assert show.await_args_list[-1].args[0] is answer  # the screen follows the answer


async def test_the_replacement_that_is_asked_for_is_told_if_it_fails_meanwhile(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    from features.misc.builder.library.core import service

    library_db.add_embed("Imported", content="old")
    after = await _asked()
    _, replace = after.ask.await_args_list[-1].args[1:]
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 0)
    monkeypatch.setattr(service, "save_template", AsyncMock(return_value=LibraryError.NO_PERMISSION))
    show = AsyncMock()

    await replace(fake_interaction(), show)

    assert show.await_args_list[-1].args[1] is None
    assert "Missing Permission" in str(show.await_args_list[-1].args[2])


async def test_an_import_is_not_asked_about_when_only_the_other_kind_has_the_name(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Imported")  # an embed template of that name is another template than a container template

    after = await _asked()

    after.ask.assert_not_awaited()
    assert _text("import.done", name="Imported") in str(_result(after)[0])


async def test_an_import_is_not_asked_about_when_only_the_server_has_the_name(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Imported")  # the import is the user's own - the template of the server is another one

    after = await _asked()

    after.ask.assert_not_awaited()
    assert _text("import.done", name="Imported") in str(_result(after)[0])


async def test_the_template_of_the_server_asks_too_when_the_server_has_the_name(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Imported")

    after = await _asked(manage_guild=True, scope="server")

    after.ask.assert_awaited_once()


async def test_nobody_is_asked_about_a_replacement_they_may_not_make(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Imported")
    session = await _session()  # does not manage the server
    after = stub()
    modal = modals.ImportModal(session, after)
    modal.file_upload = _upload(_file(_document()))
    modal.scope_select = _chosen("server")

    await modal.on_submit(fake_interaction())

    after.ask.assert_not_awaited()
    assert "Missing Permission" in str(_result(after)[1])  # it is refused outright


async def test_an_import_beyond_the_limit_is_refused(library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch) -> None:
    from features.misc.builder.library.core import service

    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 1)
    library_db.add_embed("One")

    after = await _import(_file(_document()))

    assert "Too Many Templates" in str(_result(after)[1]) and len(library_db.rows) == 1


@pytest.mark.parametrize(
    ("listed", "hint"),
    [(PayloadKind.EMBED, False), (PayloadKind.CONTAINER, True), (None, False)],
)
async def test_an_import_says_where_to_find_a_template_the_screen_does_not_list(
    library_db: FakeLibraryDb, listed: PayloadKind | None, hint: bool
) -> None:
    session = await _session()
    after = stub()
    modal = modals.ImportModal(session, after, listed=listed)  # a builder lists the templates of one kind only
    modal.file_upload = _upload(_file(_document()))  # a file with an embed template

    await modal.on_submit(fake_interaction())

    notice = str(_result(after)[0])
    assert _text("import.done", name="Imported") in notice and len(library_db.rows) == 1
    assert (_text("import.other_kind", kind=_text("kind.embed")) in notice) is hint


def test_the_scope_of_a_modal_that_asks_for_none_is_the_users_own() -> None:
    assert modals._chosen_scope(None) is TemplateScope.PERSONAL  # noqa: SLF001
    assert modals._chosen_scope(_chosen()) is TemplateScope.PERSONAL  # noqa: SLF001


_ = Folder
