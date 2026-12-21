from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Permissions, app_commands

from core.discord_api.limits import MAX_SELECT_ITEMS
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.library import commands as module
from features.misc.builder.library.commands import TemplateCommands, find_entry, template_suggestions
from features.misc.builder.library.core.models import LibraryError, TemplateKey
from features.misc.builder.library.ui.actions import open_action
from features.misc.builder.library.ui.dialogs import modals
from features.misc.builder.library.ui.screen import LibraryView
from features.misc.builder.library.ui.session import COMMAND_ACTIONS, LibrarySession, TemplateAction
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import LANGUAGE, view_text
from tests.library_support import GUILD, OTHER_USER, USER, FakeLibraryDb, catalog_of, fake_interaction
from tests.shared_support import stub

HEAD = "builder.library"


def _callback(cog: TemplateCommands) -> Any:
    """What the command runs: it takes the cog first, which the type of the callback of a command leaves out."""
    return cog.templates.callback


def _text(key: str, **variables: Any) -> str:
    return translate(LANGUAGE, f"{HEAD}.{key}", **variables)


@pytest.fixture(autouse=True)
def english(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every answer is in English; the language is looked up in the database otherwise."""
    monkeypatch.setattr(module, "get_language", AsyncMock(return_value=LANGUAGE))


@pytest.fixture
def cog() -> TemplateCommands:
    return TemplateCommands(MagicMock())


def _screen(interaction: MagicMock) -> LibraryView:
    """The template screen the command answered with."""
    return interaction.response.send_message.await_args.kwargs["view"]


def _session() -> LibrarySession:
    interaction = fake_interaction()
    return LibrarySession(
        language=LANGUAGE,
        guild_id=GUILD,
        slashcmd_author_id=USER,
        slashcmd_author=interaction.user,
        slashcmd_channel=interaction.channel,
    )


# ------------------------------------------------------------------ the command itself


def test_there_is_one_command_and_nothing_else(cog: TemplateCommands) -> None:
    (command,) = cog.get_app_commands()
    assert isinstance(command, app_commands.Command)

    assert command.name == "templates" and [parameter.name for parameter in command.parameters] == ["action", "template"]
    assert all(not parameter.required for parameter in command.parameters)
    assert [choice.value for choice in command.parameters[0].choices] == [action.value for action in COMMAND_ACTIONS]
    assert command.parameters[1].autocomplete is True


def test_export_is_offered_right_after_import(cog: TemplateCommands) -> None:
    (command,) = cog.get_app_commands()
    assert isinstance(command, app_commands.Command)

    choices = [choice.value for choice in command.parameters[0].choices]

    assert choices.index(TemplateAction.EXPORT.value) == choices.index(TemplateAction.IMPORT.value) + 1


def test_the_command_is_for_servers_and_for_whoever_may_use_the_builders(cog: TemplateCommands) -> None:
    (command,) = cog.get_app_commands()
    assert isinstance(command, app_commands.Command)

    assert command.guild_only is True and command.default_permissions == Permissions(manage_messages=True)
    assert command.allowed_installs is not None
    assert command.allowed_installs.guild is True


def test_the_command_is_called_vorlagen_in_german() -> None:
    from core.i18n.translator import lookup

    assert lookup(SupportedLanguage.GERMAN, "commands.templates.name") == "vorlagen"
    assert lookup(SupportedLanguage.ENGLISH, "commands.templates.name") == "templates"
    for action in COMMAND_ACTIONS:  # every choice is named in both languages
        for language in SupportedLanguage:
            assert lookup(language, f"commands.templates.choices.{action.value}")


async def test_the_cog_is_registered() -> None:
    client = MagicMock(add_cog=AsyncMock())

    await module.setup(client)

    assert isinstance(client.add_cog.await_args.args[0], TemplateCommands)


# ------------------------------------------------------------------ suggestions


async def test_the_suggestions_search_all_templates_not_only_the_first_25(library_db: FakeLibraryDb) -> None:
    for number in range(100):
        library_db.add_embed(f"Template {number:03}")
    library_db.add_container("Needle in a haystack")
    library_db.add_embed("Theirs: needle", user_id=OTHER_USER)

    found = await template_suggestions(fake_interaction(), "needle")
    everything = await template_suggestions(fake_interaction(), "")

    assert [choice.name.split(" · ")[0] for choice in found] == ["📜 Needle in a haystack"]
    assert len(everything) == MAX_SELECT_ITEMS  # Discord shows 25 suggestions - out of all the matches
    assert all(TemplateKey.decode(str(choice.value)) is not None and len(choice.name) <= 100 for choice in everything)


async def test_a_suggestion_tells_the_kind_and_the_owner(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Ours")

    (choice,) = await template_suggestions(fake_interaction(), "ours")

    assert _text("kind.embed") in choice.name and _text("scope.server") in choice.name


# ------------------------------------------------------------------ finding a template


async def test_a_template_is_found_by_its_key_or_by_the_name_that_was_typed(library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("Welcome")
    session = _session()

    for text in (f"e:{template}", "welcome", " Welcome "):
        found = await find_entry(session, text)
        assert not isinstance(found, LibraryError)
        assert found.name == "Welcome"


async def test_a_template_that_is_not_found_or_not_the_users_is_not_found(library_db: FakeLibraryDb) -> None:
    theirs = library_db.add_embed("Theirs", user_id=OTHER_USER)
    session = _session()

    for text in ("nothing", "e:99999", f"e:{theirs}", "theirs"):
        assert await find_entry(session, text) is LibraryError.NOT_FOUND


async def test_a_name_that_two_templates_have_is_not_guessed(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Same")
    library_db.add_container("Same")

    assert await find_entry(_session(), "same") is LibraryError.AMBIGUOUS


# ------------------------------------------------------------------ what the command does


async def test_without_arguments_the_template_screen_opens_as_a_message_only_the_member_sees(
    cog: TemplateCommands, library_db: FakeLibraryDb
) -> None:
    library_db.add_embed("Welcome")
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction)

    kwargs = interaction.response.send_message.await_args.kwargs
    assert kwargs["ephemeral"] is True
    assert isinstance(kwargs["view"], LibraryView)
    assert kwargs["view"].session.picker.selected is None
    assert _text("screen.title") in view_text(kwargs["view"])
    interaction.response.send_modal.assert_not_awaited()


async def test_with_a_template_the_screen_opens_with_it_chosen(cog: TemplateCommands, library_db: FakeLibraryDb) -> None:
    template = library_db.add_container("Rules")
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, template=f"c:{template}")

    view = _screen(interaction)
    selected = view.session.picker.selected
    assert selected is not None
    assert selected == TemplateKey(selected.kind, template)
    assert "Rules" in view_text(view)


async def test_a_template_that_is_not_found_opens_the_screen_with_the_reason(
    cog: TemplateCommands, library_db: FakeLibraryDb
) -> None:
    for text, expected in (("nothing", "Template Not Found"), ("same", "Name Ambiguous")):
        library_db.add_embed("Same")
        library_db.add_container("Same")
        interaction = fake_interaction()

        await _callback(cog)(cog, interaction, template=text)

        assert expected in view_text(_screen(interaction))
        library_db.rows.clear()


@pytest.mark.parametrize(
    ("action", "modal_class"),
    [
        (TemplateAction.SEARCH, None),
        (TemplateAction.NEW_FOLDER, modals.NewFolderModal),
        (TemplateAction.IMPORT, modals.ImportModal),
    ],
)
@pytest.mark.usefixtures("library_db")
async def test_an_action_that_needs_no_template_opens_its_modal_at_once(
    cog: TemplateCommands, action: TemplateAction, modal_class: type | None
) -> None:
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, action.value)

    opened = interaction.response.send_modal.await_args.args[0]
    assert isinstance(opened, modal_class) if modal_class else opened.__class__.__name__ == "SearchModal"
    interaction.response.send_message.assert_not_awaited()


@pytest.mark.parametrize(
    ("action", "modal_class"),
    [
        (TemplateAction.EDIT, modals.EditModal),
        (TemplateAction.DUPLICATE, modals.DuplicateModal),
        (TemplateAction.SEND, modals.SendModal),
        (TemplateAction.DELETE, modals.DeleteModal),
    ],
)
async def test_an_action_on_a_template_opens_its_modal_for_the_template_that_was_named(
    cog: TemplateCommands, library_db: FakeLibraryDb, action: TemplateAction, modal_class: type[Any]
) -> None:
    library_db.add_embed("Other")
    template = library_db.add_embed("Welcome")
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, action.value, f"e:{template}")

    opened = interaction.response.send_modal.await_args.args[0]
    assert type(opened) is modal_class and opened.entry.name == "Welcome"


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_an_action_on_a_template_without_one_opens_the_screen_and_asks_for_one(
    cog: TemplateCommands, library_db: FakeLibraryDb
) -> None:
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, TemplateAction.EDIT.value)

    assert _text("picker.nothing_chosen") in view_text(_screen(interaction))
    interaction.response.send_modal.assert_not_awaited()


async def test_the_screen_a_modal_of_the_command_ends_in_is_a_new_message(
    cog: TemplateCommands, library_db: FakeLibraryDb
) -> None:
    template = library_db.add_embed("Welcome")
    opened = fake_interaction()
    await _callback(cog)(cog, opened, TemplateAction.EDIT.value, f"e:{template}")
    modal = opened.response.send_modal.await_args.args[0]
    modal.name_input = SimpleNamespace(value="Renamed")

    submitted = fake_interaction()
    await modal.on_submit(submitted)

    kwargs = submitted.response.send_message.await_args.kwargs  # there is no message to change yet: the screen is sent
    assert kwargs["ephemeral"] is True and _text("done.updated", name="Renamed") in view_text(kwargs["view"])
    submitted.response.edit_message.assert_not_awaited()


async def test_a_modal_of_the_screen_changes_the_screen_in_place(library_db: FakeLibraryDb) -> None:
    from features.misc.builder.library.ui.screen import present

    library_db.add_embed("Welcome")
    interaction = fake_interaction()
    session = _session()
    await load_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key
    await present(interaction, session, edit=False)
    view = _screen(interaction)

    from tests.interactive.screen_support import find_button

    pressed = fake_interaction()
    await find_button(view, _text("buttons.edit")).callback(pressed)
    modal = pressed.response.send_modal.await_args.args[0]
    modal.name_input = SimpleNamespace(value="Renamed")
    submitted = fake_interaction()
    await modal.on_submit(submitted)

    assert "Renamed" in view_text(submitted.response.edit_message.await_args.kwargs["view"])
    submitted.response.send_message.assert_not_awaited()


# ------------------------------------------------------------------ the export


async def test_the_export_action_sends_the_file_of_the_template_that_was_named(
    cog: TemplateCommands, library_db: FakeLibraryDb
) -> None:
    library_db.add_embed("Other")
    template = library_db.add_embed("Welcome")
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, TemplateAction.EXPORT.value, f"e:{template}")

    sent = interaction.response.send_message.await_args
    assert sent.args[0] == _text("export.done", name="Welcome")
    assert sent.kwargs["file"].filename == "Welcome.json" and sent.kwargs["ephemeral"] is True
    assert "view" not in sent.kwargs  # the file is the answer - no screen is opened
    interaction.response.send_modal.assert_not_awaited()


@pytest.mark.usefixtures("library_db")
async def test_the_export_action_without_a_template_opens_the_screen_and_asks_for_one(cog: TemplateCommands) -> None:
    interaction = fake_interaction()

    await _callback(cog)(cog, interaction, TemplateAction.EXPORT.value)

    assert _text("picker.nothing_chosen") in view_text(_screen(interaction))
    assert "file" not in interaction.response.send_message.await_args.kwargs


async def test_an_export_of_a_template_that_is_gone_shows_the_screen_with_the_reason(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = _session()
    await load_catalog(session)
    entry = catalog_of(session).entries[0]
    library_db.rows.clear()  # deleted since the screen listed it
    interaction, after = fake_interaction(), stub()

    await open_action(session, interaction, TemplateAction.EXPORT, entry, after)

    interaction.response.send_message.assert_not_awaited()
    after.assert_awaited_once()
    assert after.await_args.args[1] is None and "Template Not Found" in after.await_args.args[2]
