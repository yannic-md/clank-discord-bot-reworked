from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Colour, Embed, NotFound
from discord.ui import ActionRow, Button, Container, Select, Separator, TextDisplay, View

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.container.util.render import StaticLayoutView
from features.misc.builder.interactive.outgoing.payload import OutgoingMessage
from features.misc.builder.library.core.models import Folder, TemplateScope
from features.misc.builder.library.operations import editing, sending
from features.misc.builder.library.ui import actions
from features.misc.builder.library.ui import screen as screen_module
from features.misc.builder.library.ui.details import load_details
from features.misc.builder.library.ui.dialogs import modals
from features.misc.builder.library.ui.picker import SearchModal
from features.misc.builder.library.ui.screen import LibraryView, dismiss, present, presenter
from features.misc.builder.library.ui.session import FOLDER_ACTIONS, TEMPLATE_ACTIONS, LibrarySession, TemplateAction
from features.misc.builder.library.ui.template_screens import load_catalog, requester_of
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    choose_value,
    component_total,
    find_button,
    view_text,
)
from tests.library_support import GUILD, USER, FakeLibraryDb, FakeUsageProvider, catalog_of, fake_interaction
from tests.shared_support import (
    erroring_into_the_handler,
    expiring_after_the_message_is_gone,
    expiring_with_a_message,
    expiring_without_a_message,
    put,
    reread,
    stub,
)

HEAD = "builder.library"
GREY, BLUE, GREEN, RED = ButtonStyle.gray, ButtonStyle.blurple, ButtonStyle.green, ButtonStyle.red


def _favourite(session: LibrarySession) -> bool:
    """Whether the first template is a favourite now. (Read in a function: an editor that saw it set believes it is.)"""
    return catalog_of(session).entries[0].favourite


def _text(key: str, **variables: Any) -> str:
    return translate(LANGUAGE, f"{HEAD}.{key}", **variables)


def _heading(key: str) -> str:
    """The heading of the screen the way it is written - so that "Template" is not found in "Templates"."""
    return f"### {_text(key)}" + chr(10)


def _template_title(name: str = "Welcome", icon: str = "👋") -> str:
    """The heading of the screen once a template is chosen: its emoji and its name."""
    return f"### {icon} ~ {name}" + chr(10)


def _session(*, manage_guild: bool = False) -> LibrarySession:
    interaction = fake_interaction(manage_guild=manage_guild)
    return LibrarySession(
        language=LANGUAGE,
        guild_id=GUILD,
        slashcmd_author_id=USER,
        slashcmd_author=interaction.user,
        slashcmd_channel=interaction.channel,
    )


async def _view(session: LibrarySession, **kwargs: Any) -> LibraryView:
    """The screen the way `present` builds it: with what is known about the chosen template."""
    chosen = session.catalog.entry(session.picker.selected) if session.catalog is not None else None
    details = await load_details(requester_of(session), chosen) if chosen is not None else None
    return LibraryView(session, details=details, **kwargs)


async def _screen(library_db: FakeLibraryDb, *, chosen: bool = True, **kwargs: Any) -> tuple[LibraryView, LibrarySession]:
    """The screen of somebody with one embed template - chosen, unless it should not be."""
    library_db.add_embed("Welcome", content="Hi {user.name}", embeds=[{"title": "Hello {server}"}])
    session = _session()
    catalog = await load_catalog(session)
    if chosen:
        session.picker.selected = catalog.entries[0].key
    return await _view(session, **kwargs), session


def _action_rows(view: LibraryView) -> list[ActionRow]:
    """The rows of the screen - the buttons of the actions first, then the picker, which starts with a dropdown."""
    return [child for child in view.children if isinstance(child, ActionRow)]


def _rows(view: LibraryView) -> list[list[Button]]:
    """The buttons above the picker, a list for each row."""
    rows: list[list[Button]] = []
    for row in _action_rows(view):
        if any(isinstance(child, Select) for child in row.children):
            break  # the picker starts here
        rows.append([button for button in row.children if isinstance(button, Button)])
    return rows


def _look(view: LibraryView) -> list[list[tuple[str, ButtonStyle]]]:
    """The label and colour of every button above the picker."""
    return [[(str(button.label), button.style) for button in row] for row in _rows(view)]


def _button(view: LibraryView, key: str, **variables: Any) -> Button:
    return find_button(view, _text(f"buttons.{key}", **variables))


def _b(key: str, style: ButtonStyle, **variables: Any) -> tuple[str, ButtonStyle]:
    """What a button looks like: its label and its colour."""
    return _text(f"buttons.{key}", **variables), style


def _shown(interaction: MagicMock) -> LibraryView:
    return interaction.response.edit_message.await_args.kwargs["view"]


def _sent(interaction: MagicMock) -> dict[str, Any]:
    return interaction.response.send_message.await_args.kwargs


# ------------------------------------------------------------------ with no template chosen


async def test_without_a_chosen_template_the_buttons_are_search_type_new_folder_and_import(
    library_db: FakeLibraryDb,
) -> None:
    view, _ = await _screen(library_db, chosen=False)

    assert _look(view) == [
        [
            _b("search", GREY),
            _b("kind", BLUE, kind=_text("kind.filter.all")),
            _b("folder_new", GREEN),
            _b("import", GREY),
        ]
    ]
    assert _heading("screen.title") in view_text(view) and _template_title() not in view_text(view)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_introduction_tells_what_templates_are_for_and_that_they_are_made_with_a_builder(
    language: SupportedLanguage,
) -> None:
    introduction = translate(language, f"{HEAD}.screen.description")

    assert "Builder" in introduction  # where they are made


async def test_the_screen_without_a_chosen_template_shows_the_introduction(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db, chosen=False)

    assert _text("screen.description") in view_text(view)


async def test_the_buttons_sit_above_the_dropdowns_with_no_line_between(library_db: FakeLibraryDb) -> None:
    for chosen in (False, True):
        view, _ = await _screen(library_db, chosen=chosen)

        kinds = [
            "dropdown" if any(isinstance(item, Select) for item in child.children) else "buttons"
            for child in view.children
            if isinstance(child, ActionRow)
        ]
        assert kinds == ["buttons"] * kinds.index("dropdown") + ["dropdown"] * kinds.count("dropdown")
        assert "buttons" in kinds and "dropdown" in kinds
        assert not any(isinstance(child, Separator) for child in view.children)
        assert [type(child) for child in view.children[:1]] == [Container]  # the texts come first


async def test_the_picker_has_neither_a_search_nor_a_type_button_of_its_own(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db, chosen=False)

    picker = _action_rows(view)[len(_rows(view)) :]
    buttons = [str(button.label) for row in picker for button in row.children if isinstance(button, Button)]
    assert picker and buttons == []  # one page, nothing of the server: not even a button to turn the pages


async def test_a_search_in_progress_is_shown_on_the_search_button(library_db: FakeLibraryDb) -> None:
    _, session = await _screen(library_db, chosen=False)
    session.picker.query = "rules"

    view = LibraryView(session)

    assert _look(view)[0][0] == ("“rules”", GREY)


async def test_the_type_button_goes_through_the_kinds_and_narrows_the_list_down(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Rules")
    view, session = await _screen(library_db, chosen=False)

    def listed(shown: LibraryView) -> list[str]:
        (select,) = [s for s in children_of(shown, Select) if str(s.options[0].value).startswith(("e:", "c:"))]
        return sorted(option.label for option in select.options)

    assert listed(view) == ["Rules", "Welcome"]
    current = "all"
    for following, expected in (("embed", ["Welcome"]), ("container", ["Rules"]), ("all", ["Rules", "Welcome"])):
        interaction = fake_interaction()
        await _button(view, "kind", kind=_text(f"kind.filter.{current}")).callback(interaction)
        view, current = _shown(interaction), following
        assert listed(view) == expected and session.picker.page == 0


async def test_with_a_chosen_folder_it_can_be_changed_in_a_row_of_its_own(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Welcome")
    _, session = await _screen(library_db, chosen=False)
    await load_catalog(session)
    session.picker.folder = folder_id

    rows = _look(LibraryView(session))

    assert [label for label, _ in rows[0]][2:] == [_text("buttons.folder_new"), _text("buttons.import")]
    assert rows[1] == [_b("folder_rename", GREY), _b("folder_delete", RED)]


async def test_a_folder_of_the_server_is_only_changed_by_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Ours", user_id=0, guild_id=GUILD)
    session = _session()
    await load_catalog(session)
    session.picker.folder = folder_id
    assert len(_rows(LibraryView(session))) == 1

    managing = _session(manage_guild=True)
    await load_catalog(managing)
    managing.picker.folder = folder_id
    assert len(_rows(LibraryView(managing))) == 2


# ------------------------------------------------------------------ with a template chosen


async def test_with_a_chosen_template_the_buttons_are_in_two_rows_with_their_colours(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db)

    assert _look(view) == [
        [
            _b("back", GREY),
            _b("send", GREEN),
            _b("content", BLUE),
            _b("edit", BLUE),
            _b("delete", RED),
        ],
        [
            _b("favourite", BLUE),
            _b("preview", GREY),
            _b("duplicate", GREY),
            _b("export", GREY),
        ],
    ]


async def test_the_search_the_close_and_the_type_button_are_gone_with_a_chosen_template(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db)

    labels = {str(child.label) for child in view.walk_children() if isinstance(child, Button)}
    assert _text("buttons.search") not in labels and _text("picker.search") not in labels
    assert not any(label.startswith(_text("buttons.kind", kind="").strip()) for label in labels)
    assert _text("buttons.folder_new") not in labels and _text("buttons.import") not in labels


async def test_a_template_that_is_a_favourite_offers_to_take_that_back_in_grey(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db)
    assert session.catalog is not None
    await library_db.set_favourite(USER, "embed", session.catalog.entries[0].key.id, True)
    await load_catalog(session)

    assert _look(await _view(session))[1][0] == _b("unfavourite", GREY)


async def test_a_template_of_the_server_is_only_changed_by_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Ours")
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = catalog.entries[0].key

    plain = _look(await _view(session))
    assert [label for label, _ in plain[0]] == [_text("buttons.back"), _text("buttons.send")]  # copy it to change it
    assert len(plain[1]) == 4

    managing = _session(manage_guild=True)
    await load_catalog(managing)
    managing.picker.selected = catalog.entries[0].key
    assert len(_look(await _view(managing))[0]) == 5


async def test_the_screen_tells_what_the_chosen_template_is(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")
    _, session = await _screen(library_db)

    text = view_text(await _view(session))

    assert _template_title() in text and _text("screen.template_description") in text
    assert _text("kind.embed") in text and _text("scope.personal") in text
    assert "{user.name}" in text and "{server}" in text  # the variables it uses
    assert _text("details.not_used") in text and "📁" not in text  # it is in no folder - so there is no line about one


async def test_the_chosen_template_is_named_by_its_own_emoji_and_name_in_the_title(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Rules *of* the @everyone", icon="📜")
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = catalog.entries[0].key

    text = view_text(await _view(session))

    assert _template_title("Rules \\*of\\* the @​everyone", "📜") in text  # what looks like markup or a mention is defused


async def test_the_chosen_template_gets_a_box_with_the_title_and_two_blocks_that_a_line_sets_apart(
    library_db: FakeLibraryDb,
) -> None:
    _, session = await _screen(library_db)

    view = await _view(session)

    box = view.children[0]
    assert isinstance(box, Container)
    assert [type(child) for child in box.children] == [TextDisplay, Separator, TextDisplay, Separator, TextDisplay]
    title, general, content = (child.content for child in box.children if isinstance(child, TextDisplay))
    assert title.startswith(_template_title())
    assert _text("details.type", kind=_text("kind.embed"), parts=_text("details.parts.embed", count=1)) in general
    assert _text("details.used_in", used=_text("details.not_used")) in content
    assert component_total(view) <= MAX_V2_TOTAL_COMPONENTS


async def test_without_details_the_screen_falls_back_to_its_general_text(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db, chosen=True)
    plain = LibraryView(session)  # nothing is known about the template (it could not be loaded)

    assert _heading("screen.title") in view_text(plain) and _template_title() not in view_text(plain)
    assert len(_rows(plain)) == 2  # the buttons are those of a chosen template all the same
    assert view is not plain


async def test_back_lets_go_of_the_template_and_shows_the_screen_before(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db)
    interaction = fake_interaction()

    await _button(view, "back").callback(interaction)

    assert session.picker.selected is None
    assert [label for label, _ in _look(_shown(interaction))[0]][0] == _text("buttons.search")


async def test_a_notice_is_green_and_an_error_red(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db, notice="All done", error="Oops")

    colours = {child.accent_colour for child in view.children if isinstance(child, Container)}
    assert Colour.green() in colours and Colour.red() in colours and "All done" in view_text(view)


async def test_templates_of_both_kinds_are_listed(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Rules")
    view, _ = await _screen(library_db)

    (select,) = [s for s in children_of(view, Select) if str(s.options[0].value).startswith(("e:", "c:"))]
    assert sorted(option.label for option in select.options) == ["Rules", "Welcome"]


async def test_the_fullest_screen_still_fits_into_a_message(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")
    for number in range(300):
        library_db.add_embed(f"T{number:03}")
    session = _session(manage_guild=True)
    catalog = await load_catalog(session)

    overview = LibraryView(session, notice="Done", error="Oops")
    session.picker.selected = catalog.entries[0].key
    chosen = await _view(session, notice="Done", error="Oops")

    assert component_total(overview) <= 40 and component_total(chosen) <= 40


# ------------------------------------------------------------------ the buttons that ask first


@pytest.mark.parametrize(
    ("key", "modal_class"),
    [
        ("send", modals.SendModal),
        ("edit", modals.EditModal),
        ("duplicate", modals.DuplicateModal),
        ("delete", modals.DeleteModal),
    ],
)
async def test_a_button_for_a_template_that_needs_to_know_more_opens_its_modal(
    library_db: FakeLibraryDb, key: str, modal_class: type
) -> None:
    view, _ = await _screen(library_db)
    interaction = fake_interaction()

    await _button(view, key).callback(interaction)

    assert isinstance(interaction.response.send_modal.await_args.args[0], modal_class)


@pytest.mark.parametrize(
    ("key", "modal_class"),
    [("folder_new", modals.NewFolderModal), ("import", modals.ImportModal), ("search", SearchModal)],
)
async def test_a_button_of_the_library_opens_its_modal(library_db: FakeLibraryDb, key: str, modal_class: type) -> None:
    view, _ = await _screen(library_db, chosen=False)
    interaction = fake_interaction()

    await _button(view, key).callback(interaction)

    assert isinstance(interaction.response.send_modal.await_args.args[0], modal_class)


async def test_the_folder_buttons_open_their_modals_for_the_folder_that_is_chosen(library_db: FakeLibraryDb) -> None:
    folder_id = library_db.add_folder("Welcome")
    _, session = await _screen(library_db, chosen=False)
    await load_catalog(session)
    session.picker.folder = folder_id
    view = LibraryView(session)

    for key, modal_class in (("folder_rename", modals.RenameFolderModal), ("folder_delete", modals.DeleteFolderModal)):
        interaction = fake_interaction()
        await _button(view, key).callback(interaction)
        assert isinstance(interaction.response.send_modal.await_args.args[0], modal_class)


@pytest.mark.usefixtures("library_db")
async def test_an_action_without_what_it_acts_on_says_so() -> None:
    session = _session()
    await load_catalog(session)

    for action in (*TEMPLATE_ACTIONS, *FOLDER_ACTIONS):
        after = stub()
        interaction = fake_interaction()
        await actions.open_action(session, interaction, action, None, after)

        key = "picker.nothing_chosen" if action in TEMPLATE_ACTIONS else "picker.no_folder"
        after.assert_awaited_once_with(interaction, None, _text(key))
        interaction.response.send_modal.assert_not_awaited()


@pytest.mark.usefixtures("library_db")
async def test_the_search_asks_and_shows_the_screen_narrowed_down() -> None:
    session = _session()
    after = stub()
    interaction = fake_interaction()

    await actions.open_action(session, interaction, TemplateAction.SEARCH, None, after)
    modal = interaction.response.send_modal.await_args.args[0]
    modal.query_input = SimpleNamespace(value="rules")
    submitted = fake_interaction()
    await modal.on_submit(submitted)

    assert session.picker.query == "rules"
    after.assert_awaited_once_with(submitted, None, None)


async def test_the_question_before_deleting_names_the_places_that_use_the_template(library_db: FakeLibraryDb) -> None:
    from features.misc.builder.library.operations import usage

    template = library_db.add_embed("Used")
    session = _session()
    catalog = await load_catalog(session)
    entry = catalog.entries[0]
    assert await actions.delete_warning(session, entry) == ""
    await library_db.record_usage("embed", template, GUILD, "test", "a")
    usage.register_provider(FakeUsageProvider())
    try:
        warning = await actions.delete_warning(session, entry)
    finally:
        usage.unregister_provider("test")

    assert "A button" in warning and "Used" in warning


# ------------------------------------------------------------------ the preview


async def test_an_embed_template_is_previewed_for_the_member_with_a_back_button_below(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db)
    session.slashcmd_channel.guild.name = "Clank HQ"
    interaction = fake_interaction()

    await _button(view, "preview").callback(interaction)

    sent = _sent(interaction)
    assert sent["content"] == "Hi Yannic" and sent["embeds"][0].title == "Hello Clank HQ" and sent["ephemeral"] is True
    assert isinstance(sent["view"], View)
    assert [str(b.label) for b in sent["view"].children if isinstance(b, Button)] == [_text("buttons.back")]
    selected = session.picker.selected
    assert selected is not None
    assert (USER, "embed", selected.id) in library_db.states


async def test_a_container_template_is_previewed_as_a_layout_with_the_back_button_at_the_very_bottom(
    library_db: FakeLibraryDb,
) -> None:
    library_db.add_container("Rules", components=[{"kind": "text_display", "content": "Hi {user.name}"}])
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = catalog.entries[0].key
    interaction = fake_interaction()

    await _button(await _view(session), "preview").callback(interaction)

    layout = _sent(interaction)["view"]
    *_, last = layout.children
    assert isinstance(last, ActionRow)
    assert [str(b.label) for b in last.children if isinstance(b, Button)] == [_text("buttons.back")]
    assert [child.content for child in layout.walk_children() if hasattr(child, "content")] == ["Hi Yannic"]
    assert layout.timeout is not None  # it waits for the click now - and not for ever


async def test_a_preview_that_has_no_room_left_for_a_back_button_is_sent_without_one(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _ = await _screen(library_db)
    full = StaticLayoutView([TextDisplay(f"Text {number}") for number in range(39)])  # a message holds 40 components
    monkeypatch.setattr(sending, "shown_message", AsyncMock(return_value=OutgoingMessage(view=full)))
    interaction = fake_interaction()

    await _button(view, "preview").callback(interaction)

    layout = _sent(interaction)["view"]
    assert layout is full
    assert not any(isinstance(child, ActionRow) for child in layout.children)
    assert layout.timeout is None


async def test_a_preview_with_exactly_the_room_for_the_back_button_gets_one(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _ = await _screen(library_db)
    nearly = StaticLayoutView([TextDisplay(f"Text {number}") for number in range(38)])
    monkeypatch.setattr(sending, "shown_message", AsyncMock(return_value=OutgoingMessage(view=nearly)))
    interaction = fake_interaction()

    await _button(view, "preview").callback(interaction)

    assert component_total(_sent(interaction)["view"]) == 40


async def test_the_back_button_of_a_preview_takes_the_preview_away() -> None:
    interaction = fake_interaction()
    interaction.delete_original_response = AsyncMock()

    await dismiss(interaction)

    interaction.response.defer.assert_awaited_once()
    interaction.delete_original_response.assert_awaited_once()


async def test_a_preview_that_is_gone_already_does_not_break_the_back_button() -> None:
    interaction = fake_interaction()
    interaction.delete_original_response = AsyncMock(side_effect=NotFound(SimpleNamespace(status=404, reason="x"), "gone"))

    await dismiss(interaction)  # does not raise

    interaction.delete_original_response.assert_awaited_once()


async def test_a_template_with_nothing_in_it_is_not_previewed(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Empty", embeds=[], content="")
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = next(e.key for e in catalog.entries if e.name == "Empty")
    interaction = fake_interaction()

    await _button(await _view(session), "preview").callback(interaction)

    assert "Empty Template" in view_text(_shown(interaction))


# ------------------------------------------------------------------ the other buttons


@pytest.mark.parametrize("key", ["preview", "content", "favourite", "export"])
async def test_a_button_for_a_template_that_is_not_there_any_more_says_so(library_db: FakeLibraryDb, key: str) -> None:
    view, session = await _screen(library_db)
    assert session.catalog is not None
    session.catalog.entries.clear()  # it is gone from what the screen knows
    interaction = fake_interaction()

    await _button(view, key).callback(interaction)

    assert _text("picker.nothing_chosen") in view_text(_shown(interaction))


@pytest.mark.parametrize("key", ["preview", "favourite", "export"])
async def test_a_template_that_was_deleted_meanwhile_is_told_and_forgotten(library_db: FakeLibraryDb, key: str) -> None:
    view, session = await _screen(library_db)
    library_db.rows.clear()
    interaction = fake_interaction()

    await _button(view, key).callback(interaction)

    assert "Template Not Found" in view_text(_shown(interaction))
    assert session.catalog is not None
    assert session.catalog.entries == []


async def test_the_message_content_of_a_template_is_changed_in_its_builder(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, session = await _screen(library_db)
    opened = AsyncMock()
    monkeypatch.setattr(editing, "open_in_builder", opened)
    interaction = fake_interaction()

    await _button(view, "content").callback(interaction)

    opened.assert_awaited_once_with(interaction, LANGUAGE, catalog_of(session).entries[0])


async def test_the_favourite_is_made_and_taken_back(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db)

    first = fake_interaction()
    await _button(view, "favourite").callback(first)
    assert _text("done.favourited", name="Welcome") in view_text(_shown(first))
    assert session.catalog is not None
    assert session.catalog.entries[0].favourite

    second = fake_interaction()
    await _button(_shown(first), "unfavourite").callback(second)
    assert _text("done.unfavourited", name="Welcome") in view_text(_shown(second))
    assert not _favourite(session)
    assert _look(_shown(second))[1][0] == _b("favourite", BLUE)


async def test_a_template_is_exported_as_a_file_to_the_member_only(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db)
    interaction = fake_interaction()

    await _button(view, "export").callback(interaction)

    sent = _sent(interaction)
    assert sent["file"].filename == "Welcome.json" and sent["ephemeral"] is True
    assert b"clank-template" in sent["file"].fp.read()
    assert interaction.response.send_message.await_args.args[0] == _text("export.done", name="Welcome")


# ------------------------------------------------------------------ choosing and paging


async def test_choosing_a_template_shows_the_screen_with_it_selected(library_db: FakeLibraryDb) -> None:
    view, session = await _screen(library_db, chosen=False)
    session.active_view = view  # the screen that is shown now
    (select,) = [s for s in children_of(view, Select) if s.options[0].value.startswith("e:")]

    interaction = await choose_value(select, select.options[0].value)

    shown = _shown(interaction)
    assert session.picker.selected is not None
    assert _template_title() in view_text(shown)
    assert shown is not view and session.active_view is shown and view.is_finished()  # the old screen stops waiting


async def test_turning_the_page_shows_the_screen_again(library_db: FakeLibraryDb) -> None:
    for number in range(300):
        library_db.add_embed(f"T{number:03}")
    session = _session()
    await load_catalog(session)
    view = LibraryView(session)

    interaction = fake_interaction()
    await find_button(view, _text("picker.next")).callback(interaction)

    assert session.picker.page == 1
    assert isinstance(_shown(interaction), LibraryView)


async def test_the_folder_dropdown_has_every_view_with_a_description(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")
    view, _ = await _screen(library_db, chosen=False)

    (select,) = [s for s in children_of(view, Select) if s.options[0].value == "all"]

    assert [option.value for option in select.options] == [
        "all",
        "favourites",
        "personal",
        "server",
        "alphabetical",
        "created",
        select.options[6].value,
    ]
    assert all(option.description for option in select.options)


# ------------------------------------------------------------------ showing the screen


@pytest.mark.usefixtures("library_db")
async def test_the_screen_starts_as_a_message_of_its_own_and_is_then_changed_in_place() -> None:
    session = _session()
    await load_catalog(session)

    started = fake_interaction()
    await present(started, session, edit=False)
    edited = fake_interaction()
    await present(edited, session, edit=True, notice="Done")

    sent = started.response.send_message.await_args.kwargs
    assert sent["ephemeral"] is True and sent["view"].message is started.original_response.return_value
    assert edited.response.edit_message.await_args.kwargs["view"].message is edited.original_response.return_value
    assert sent["view"].is_finished() and session.active_view is edited.response.edit_message.await_args.kwargs["view"]


async def test_the_screen_loads_what_it_tells_about_the_chosen_template(library_db: FakeLibraryDb) -> None:
    _, session = await _screen(library_db)
    interaction = fake_interaction()

    await present(interaction, session, edit=False)

    assert _template_title() in view_text(_sent(interaction)["view"])


async def test_after_a_modal_the_templates_are_loaded_again_and_a_template_that_is_gone_is_not_chosen(
    library_db: FakeLibraryDb,
) -> None:
    template = library_db.add_embed("Welcome")
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = catalog.entries[0].key
    del library_db.rows[("embed", template)]
    interaction = fake_interaction()

    await presenter(session, edit=True)(interaction, "Done", None)

    assert session.catalog is not None
    assert session.catalog.entries == []
    assert reread(session.picker.selected) is None
    assert "Done" in view_text(_shown(interaction))


async def test_a_screen_that_expires_disables_what_it_has(library_db: FakeLibraryDb) -> None:
    view, _ = await _screen(library_db)
    controls = [child for child in view.walk_children() if isinstance(child, Button | Select)]

    await expiring_without_a_message(view)
    await expiring_with_a_message(view, controls)
    await expiring_after_the_message_is_gone(view)


async def test_an_error_of_a_control_goes_to_the_central_handler(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _ = await _screen(library_db)

    await erroring_into_the_handler(view, monkeypatch, screen_module)


def test_a_folder_that_does_not_exist_is_no_chosen_folder() -> None:
    session = _session()
    session.picker.folder = 5
    assert actions.chosen_folder(session) is None  # no catalog yet
    put(session, catalog=SimpleNamespace(folder=lambda folder_id: Folder(folder_id, "F", "📁", TemplateScope.PERSONAL)))
    assert actions.chosen_folder(session) is not None
    session.picker.folder = "favourites"
    assert actions.chosen_folder(session) is None


_ = Embed
