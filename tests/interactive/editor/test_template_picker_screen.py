from types import SimpleNamespace
from typing import Any

from discord.ui import Button, Select

from core.i18n.translator import translate
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload, PayloadKind
from features.misc.builder.library.core.models import TemplateKey
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    button_item,
    children_of,
    choose_value,
    click_button,
    find_button,
    make_interaction,
    shown_view,
    view_text,
)
from tests.library_support import GUILD, FakeLibraryDb
from tests.shared_support import reread

KIND = {"embed": PayloadKind.EMBED, "container": PayloadKind.CONTAINER}


def _is_picker(screens: SimpleNamespace, view: object) -> bool:
    """Whether `view` is the template picker of this builder. (A function and not `type(view) is ...` in the test: an
    editor that narrows the view by that takes what follows for unreachable.)"""
    return type(view) is screens.views.TemplatePickerView


def _text(key: str) -> str:
    return translate(LANGUAGE, f"builder.library.{key}")


def _add(screens: SimpleNamespace, library_db: FakeLibraryDb, name: str = "Welcome", **fields: Any) -> int:
    """A template of the server of the kind the builder makes, and one of the other kind that must not be offered."""
    if screens.name == "embed":
        library_db.add_container("Other kind", user_id=0, guild_id=GUILD)
        return library_db.add_embed(name, content="Hello", embeds=[{"title": "Hi"}], user_id=0, guild_id=GUILD, **fields)
    library_db.add_embed("Other kind", user_id=0, guild_id=GUILD)
    return library_db.add_container(
        name, components=[{"kind": "text_display", "content": "Hi"}], user_id=0, guild_id=GUILD, **fields
    )


def _add_personal(screens: SimpleNamespace, library_db: FakeLibraryDb, name: str = "Mine") -> int:
    """A template of the user of the kind the builder makes - which no message action may take."""
    if screens.name == "embed":
        return library_db.add_embed(name, content="Hello", embeds=[{"title": "Hi"}])
    return library_db.add_container(name, components=[{"kind": "text_display", "content": "Hi"}])


def _selects(view: AnyView) -> list[Select]:
    return children_of(view, Select)


async def _open(screens: SimpleNamespace) -> AnyView:
    """The picker, opened from the screen of a new message action."""
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id)
    return shown_view(await click_button(view, _text("picker.button")))


async def test_the_template_button_opens_a_picker_with_the_templates_of_this_builder(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    _add(screens, library_db)

    picker = await _open(screens)

    assert _is_picker(screens, picker)
    (select,) = _selects(picker)
    assert [option.label for option in select.options] == ["Welcome"]  # nothing of the other builder
    assert _text("picker.title") in view_text(picker)
    assert find_button(picker, _text("picker.use")).disabled is True


async def test_only_the_templates_of_the_server_are_offered_never_those_of_the_user(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    _add(screens, library_db, "Ours")
    _add_personal(screens, library_db, "Mine")
    library_db.add_folder("My folder")  # a folder of the user is no use either

    picker = await _open(screens)

    options = [option.label for select in _selects(picker) for option in select.options]
    assert options == ["Ours"]  # nothing the user keeps for themselves
    assert "tpl_folder" not in [getattr(child, "custom_id", None) for child in children_of(picker, Select)]
    assert _text("picker.description") in view_text(picker)


async def test_the_folders_of_the_server_are_offered_without_the_views_of_the_owners(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    _add(screens, library_db, "Ours")
    library_db.add_folder("Ours", user_id=0, guild_id=GUILD)
    library_db.add_folder("Mine")

    picker = await _open(screens)

    folders = next(s for s in children_of(picker, Select) if s.options[0].value == "all")
    values = [option.value for option in folders.options]
    assert "personal" not in values and "server" not in values and len(values) == 5  # all, favourites, A-Z, new, "Ours"


async def test_a_template_of_the_user_that_was_chosen_before_is_forgotten(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    personal = _add_personal(screens, library_db)
    session = screens.session
    session.action_picker.selected = TemplateKey(KIND[screens.name], personal)

    picker = await _open(screens)

    assert reread(session.action_picker.selected) is None
    assert find_button(picker, _text("picker.use")).disabled is True


async def test_more_than_25_templates_are_all_there_to_choose_from(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    for number in range(60):
        _add(screens, library_db, f"T{number:03}")

    picker = await _open(screens)

    selects = _selects(picker)
    assert sum(len(select.options) for select in selects) >= 50 and all(len(select.options) <= 25 for select in selects)


async def test_a_template_that_is_chosen_is_taken_as_a_snapshot_of_the_message(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    template_id = _add(screens, library_db)
    button = button_item(screens)
    shown = shown_view(
        await click_button(screens.views.MessageActionView(screens.session, button.id), _text("picker.button"))
    )

    chosen = await choose_value(_selects(shown)[0], _selects(shown)[0].options[0].value)
    picker = shown_view(chosen)
    assert _is_picker(screens, picker)
    assert find_button(picker, _text("picker.use")).disabled is False

    used = await click_button(picker, _text("picker.use"))
    action_view = shown_view(used)
    assert type(action_view) is screens.views.MessageActionView
    await click_button(action_view, "Save")

    (action,) = button.config.actions
    payload = action.payload
    assert payload is not None
    assert payload.kind is KIND[screens.name]
    assert payload.template_name == "Welcome"
    assert payload.template_id == template_id and payload.data  # the snapshot is the payload of the template


async def test_going_back_keeps_the_message_as_it_was(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    _add(screens, library_db)
    button = button_item(screens, Action(ActionType.REPLY, payload=MessagePayload("Hello {user}")))
    view = screens.views.MessageActionView(screens.session, button.id, index=0)
    picker = shown_view(await click_button(view, _text("picker.button")))

    back = await click_button(picker, translate(LANGUAGE, "builder.buttons.back"))

    assert type(shown_view(back)) is screens.views.MessageActionView and "Hello" in view_text(shown_view(back))
    assert button.config.actions[0].payload == MessagePayload("Hello {user}")


async def test_a_template_can_be_looked_at_before_it_is_used(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    _add(screens, library_db)
    picker = await _open(screens)
    chosen = shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))

    preview = shown_view(await click_button(chosen, translate(LANGUAGE, "builder.buttons.preview")))
    assert type(preview) is screens.views.TemplatePreviewView

    back = await click_button(preview, translate(LANGUAGE, "builder.buttons.back"))
    assert type(shown_view(back)) is screens.views.TemplatePickerView


async def test_a_template_that_was_deleted_meanwhile_is_told_and_not_taken(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    template_id = _add(screens, library_db)
    picker = await _open(screens)
    chosen = shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))
    del library_db.rows[(screens.name, template_id)]

    used = await click_button(chosen, _text("picker.use"))

    assert type(shown_view(used)) is screens.views.TemplatePickerView
    assert "Template Not Found" in view_text(shown_view(used))
    assert find_button(shown_view(used), _text("picker.use")).disabled is True  # it is not in the list any more


async def test_a_template_with_nothing_in_it_is_not_taken(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    if screens.name == "embed":
        library_db.add_embed("Empty", embeds=[], content="", user_id=0, guild_id=GUILD)
    else:
        library_db.add_container("Empty", components=[], user_id=0, guild_id=GUILD)
    picker = await _open(screens)
    chosen = shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))

    used = await click_button(chosen, _text("picker.use"))

    assert type(shown_view(used)) is screens.views.TemplatePickerView and "Empty Template" in view_text(shown_view(used))


def _buttons_in_order(view: AnyView) -> list[str]:
    """The labels of the buttons of the screen, from the first row on."""
    return [str(button.label) for button in children_of(view, Button)]


async def test_the_search_is_the_second_button_right_after_back(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    _add(screens, library_db)
    back, search, use = (
        translate(LANGUAGE, "builder.buttons.back"),
        _text("picker.search"),
        _text("picker.use"),
    )

    picker = await _open(screens)
    assert _buttons_in_order(picker) == [back, search, use]

    chosen = shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))
    assert _buttons_in_order(chosen) == [back, search, use, translate(LANGUAGE, "builder.buttons.preview")]


async def test_with_several_pages_the_search_stays_in_the_first_row_and_only_the_pages_are_left_below(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    library_db.add_folder("Welcome", user_id=0, guild_id=GUILD)
    for number in range(120):
        _add(screens, library_db, f"T{number:03}")

    labels = _buttons_in_order(await _open(screens))

    assert labels[:3] == [translate(LANGUAGE, "builder.buttons.back"), _text("picker.search"), _text("picker.use")]
    assert labels[3:] == ["1/3", _text("picker.next")]  # the pages
    assert labels.count(_text("picker.search")) == 1  # not once more below


async def test_the_search_narrows_the_list_down_to_the_templates_that_match(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    _add(screens, library_db, "Rules of the house")
    _add(screens, library_db, "Welcome")
    picker = await _open(screens)
    opened = await click_button(picker, _text("picker.search"))
    modal = opened.response.send_modal.await_args.args[0]
    modal.query_input = SimpleNamespace(value="rules")

    answered = make_interaction()
    await modal.on_submit(answered)

    options = [option.label for select in _selects(shown_view(answered)) for option in select.options]
    assert options == ["Rules of the house"]


async def test_the_picker_fits_the_screen(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")
    for number in range(300):
        _add(screens, library_db, f"T{number:03}")

    picker = await _open(screens)

    buttons = [child for child in picker.walk_children() if isinstance(child, Button)]
    assert buttons and len(_selects(picker)) <= 4
    if screens.name == "embed":
        rows = [row for child in picker.children if (row := child.row) is not None]  # (`row` is a property)
        assert max(rows) <= 4


async def _chosen(screens: SimpleNamespace, library_db: FakeLibraryDb, **fields: Any) -> AnyView:
    """The picker with one template chosen."""
    _add(screens, library_db, **fields)
    picker = await _open(screens)
    return shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))


async def test_using_or_previewing_without_a_chosen_template_asks_for_one(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    _add(screens, library_db)
    picker = await _open(screens)
    use = await find_button(picker, _text("picker.use")).callback(make_interaction())
    assert use is None

    chosen = await _chosen(screens, library_db)
    screens.session.action_picker.selected = TemplateKey(KIND[screens.name], 999)  # the template is not in the list
    for label in (_text("picker.use"), translate(LANGUAGE, "builder.buttons.preview")):
        answered = await click_button(chosen, label)
        assert _text("picker.nothing_chosen") in view_text(shown_view(answered))


async def test_a_template_that_cannot_be_loaded_for_the_preview_is_told(
    screens: SimpleNamespace, library_db: FakeLibraryDb
) -> None:
    chosen = await _chosen(screens, library_db)
    library_db.rows.clear()

    answered = await click_button(chosen, translate(LANGUAGE, "builder.buttons.preview"))

    assert "Template Not Found" in view_text(shown_view(answered))
    assert find_button(shown_view(answered), _text("picker.use")).disabled is True  # it is gone from the list as well


async def test_a_template_that_has_nothing_to_show_is_told(screens: SimpleNamespace, library_db: FakeLibraryDb) -> None:
    if screens.name == "embed":
        junk: list[Any] = ["junk"]  # what is no embed
        library_db.add_embed("Broken", embeds=junk, content="", user_id=0, guild_id=GUILD)
    else:
        library_db.add_container("Broken", components=[{"kind": "nonsense"}], user_id=0, guild_id=GUILD)
    picker = await _open(screens)
    chosen = shown_view(await choose_value(_selects(picker)[0], _selects(picker)[0].options[0].value))

    answered = await click_button(chosen, translate(LANGUAGE, "builder.buttons.preview"))

    assert translate(LANGUAGE, "builder.info.preview.empty") in view_text(shown_view(answered))
