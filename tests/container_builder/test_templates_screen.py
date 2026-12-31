from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, NotFound, Permissions
from discord.ui import ActionRow, Button, Container, Select

from core.discord_api.limits import MAX_SELECT_ITEMS
from core.i18n.translator import translate
from features.misc.builder.container.modals.templates import SaveTemplateModal
from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.container.views import templates as screen_module
from features.misc.builder.container.views.base import component_count
from features.misc.builder.container.views.gui import MainView

# noinspection PyProtectedMember
from features.misc.builder.container.views.templates import (
    TemplatesView,
    _flag_unreachable_media,
    saved_status_box,
    template_status_box,
)
from features.misc.builder.interactive.outgoing.template_text import SaveStatus
from features.misc.builder.library.core import service
from features.misc.builder.library.operations import usage
from features.misc.builder.library.ui.template_screens import reload_catalog
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    children_of,
    choose_value,
    click_button,
    find_button,
    make_interaction,
    shown_view,
    text_of,
    view_text,
)
from tests.library_support import GUILD, USER, FakeLibraryDb, FakeUsageProvider
from tests.shared_support import filled_save_modal, reread

TEXT, BOX, GALLERY = ComponentKind.TEXT_DISPLAY, ComponentKind.CONTAINER, ComponentKind.MEDIA_GALLERY
MEDIA = "https://cdn.example/a.png"


def _text(session: ContainerBuilderSession, content: str) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=TEXT, content=content)


def _data(session: ContainerBuilderSession, *nodes: ComponentNode) -> list[dict[str, object]]:
    return [node_to_data(node, session.library) for node in nodes]


def _add(library_db: FakeLibraryDb, session: ContainerBuilderSession, name: str = "Rules", content: str = "Rules!") -> int:
    return library_db.add_container(name, components=_data(session, _text(session, content)))


async def _screen(session: ContainerBuilderSession) -> TemplatesView:
    """The template screen as the main screen opens it: with the templates of the user loaded."""
    await reload_catalog(session)
    return TemplatesView(session)


def _selects(view: AnyView) -> list[Select]:
    return children_of(view, Select)


def _status_boxes(view: AnyView) -> list[Container]:
    return [child for child in view.children if isinstance(child, Container)]


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


# ------------------------------------------------------------------ the boxes after saving and loading


def test_a_loaded_template_is_confirmed_in_green() -> None:
    box = template_status_box(LANGUAGE, "Rules", count=3, dropped=0, broken_links=0)

    assert box.accent_colour == Colour.green()
    assert text_of(box.children[0]) == t(LANGUAGE, "info.templates.loaded", count=3, name="Rules")


def test_components_that_could_not_be_rebuilt_and_dead_links_are_warned_about_in_orange() -> None:
    box = template_status_box(LANGUAGE, "Rules", count=3, dropped=2, broken_links=1)

    assert box.accent_colour == Colour.orange()
    assert text_of(box.children[0]) == "\n".join(
        [t(LANGUAGE, "info.templates.broken_components", count=2), t(LANGUAGE, "info.templates.broken_links", count=1)]
    )


def test_a_single_warning_is_not_padded_with_the_other() -> None:
    only_links = template_status_box(LANGUAGE, "Rules", count=3, dropped=0, broken_links=4)

    assert text_of(only_links.children[0]) == t(LANGUAGE, "info.templates.broken_links", count=4)


def test_a_saved_template_is_confirmed_in_green_and_a_warning_about_its_variables_is_orange() -> None:
    assert saved_status_box(SaveStatus("Saved", warning=False)).accent_colour == Colour.green()
    assert saved_status_box(SaveStatus("Saved, but", warning=True)).accent_colour == Colour.orange()


# ------------------------------------------------------------------ what the screen shows


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_without_templates_there_is_nothing_to_choose_or_delete(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    view = await _screen(session)
    (select,) = _selects(view)

    assert select.disabled is True and select.placeholder == translate(LANGUAGE, "builder.library.picker.empty")
    assert find_button(view, ts(LANGUAGE, "buttons.template_delete")).disabled is True
    assert t(LANGUAGE, "info.templates.title") in view_text(view)


async def test_the_templates_are_listed_and_the_chosen_one_is_selected(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    _add(library_db, session, "Rules")
    _add(library_db, session, "Welcome")
    await _screen(session)
    assert session.catalog is not None
    session.picker.selected = session.catalog.entries[1].key
    view = TemplatesView(session)
    (select,) = _selects(view)

    assert [(option.label, option.default) for option in select.options] == [("Rules", False), ("Welcome", True)]
    assert select.disabled is False
    assert find_button(view, ts(LANGUAGE, "buttons.template_delete")).disabled is False


async def test_turning_the_page_shows_the_screen_again_with_the_next_templates(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    for number in range(300):
        _add(library_db, session, f"T{number:03}")
    view = await _screen(session)

    interaction = await click_button(view, translate(LANGUAGE, "builder.library.picker.next"))

    assert session.picker.page == 1
    assert isinstance(shown_view(interaction), TemplatesView)
    assert _selects(shown_view(interaction))[0].options[0].label == "T125"  # the screen holds five dropdowns of 25


async def test_only_the_container_templates_are_listed(session: ContainerBuilderSession, library_db: FakeLibraryDb) -> None:
    _add(library_db, session, "Rules")
    library_db.add_embed("Welcome")

    (select,) = _selects(await _screen(session))

    assert [option.label for option in select.options] == ["Rules"]


async def test_deleting_needs_a_template_that_is_chosen(session: ContainerBuilderSession, library_db: FakeLibraryDb) -> None:
    _add(library_db, session)

    assert find_button(await _screen(session), ts(LANGUAGE, "buttons.template_delete")).disabled is True


async def test_more_than_25_templates_get_more_dropdowns_instead_of_being_cut_off(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    for number in range(MAX_SELECT_ITEMS * 3 + 7):
        _add(library_db, session, f"T{number:03}")

    selects = _selects(await _screen(session))

    assert [len(select.options) for select in selects] == [MAX_SELECT_ITEMS, MAX_SELECT_ITEMS, MAX_SELECT_ITEMS, 7]


def _rows(view: AnyView) -> list[list[str]]:
    """What is in each row of the screen: the labels of its buttons, `dropdown` for a dropdown."""
    return [
        [str(item.label) if isinstance(item, Button) else "dropdown" for item in row.children]
        for row in view.children
        if isinstance(row, ActionRow)
    ]


async def test_the_buttons_are_in_two_rows_above_the_dropdowns(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_folder("Welcome")
    for number in range(120):
        _add(library_db, session, f"T{number:03}")

    rows = _rows(await _screen(session))

    assert rows == [
        [
            ts(LANGUAGE, "buttons.back"),
            ts(LANGUAGE, "buttons.template_save"),
            ts(LANGUAGE, "buttons.template_delete"),
            translate(LANGUAGE, "builder.library.buttons.import"),  # (the export takes its place once a template is chosen)
        ],
        [
            translate(LANGUAGE, "builder.library.picker.search"),
            translate(LANGUAGE, "builder.library.buttons.favourite"),
            "1/2",  # the pages come after them
            translate(LANGUAGE, "builder.library.picker.next"),
        ],
        ["dropdown"],  # the folders
        *[["dropdown"]] * 4,  # and four dropdowns of 25 templates
    ]


async def test_without_pages_the_second_row_has_the_search_and_the_favourite_only(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    _add(library_db, session)

    rows = _rows(await _screen(session))

    assert rows[1] == [
        translate(LANGUAGE, "builder.library.picker.search"),
        translate(LANGUAGE, "builder.library.buttons.favourite"),
    ]
    assert rows[2:] == [["dropdown"]]


async def test_the_screen_stays_within_the_components_of_a_message(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_folder("Welcome")
    for number in range(300):
        _add(library_db, session, f"T{number:03}")
    session.picker.selected = None

    view = await _screen(session)

    assert component_count(view) <= 40 and len(_selects(view)) == 5  # the folders and four dropdowns


def test_a_status_and_an_error_are_shown(session: ContainerBuilderSession) -> None:
    status: Container = Container(saved_status_box(SaveStatus("All saved", warning=False)).children[0])

    text = view_text(TemplatesView(session, status=status, error="Oops", warning="Careful"))

    assert "All saved" in text and "Oops" in text and "Careful" in text


# ------------------------------------------------------------------ the buttons


@pytest.mark.usefixtures("library_db")
async def test_back_leads_to_the_main_screen(session: ContainerBuilderSession) -> None:
    interaction = await click_button(await _screen(session), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MainView)


@pytest.mark.usefixtures("library_db")
async def test_saving_opens_the_modal(session: ContainerBuilderSession) -> None:
    interaction = await click_button(await _screen(session), ts(LANGUAGE, "buttons.template_save"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], SaveTemplateModal)


async def test_the_chosen_template_is_deleted_and_the_list_is_read_again(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    _add(library_db, session, "Rules")
    _add(library_db, session, "Welcome")
    await reload_catalog(session)
    assert session.catalog is not None
    session.picker.selected = session.catalog.entries[0].key

    interaction = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete"))

    assert [entry.name for entry in session.catalog.entries] == ["Welcome"]
    assert reread(session.picker.selected) is None
    assert isinstance(shown_view(interaction), TemplatesView)


async def test_a_template_that_is_still_used_is_only_deleted_after_a_warning(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    template_id = _add(library_db, session, "Rules")
    await reload_catalog(session)
    assert session.catalog is not None
    session.picker.selected = session.catalog.entries[0].key
    await library_db.record_usage("container", template_id, GUILD, "test", "place:1")
    usage.register_provider(FakeUsageProvider())
    try:
        first = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete"))
        assert len(library_db.rows) == 1 and "A button" in view_text(shown_view(first))

        second = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete"))
        assert library_db.rows == {}
        assert isinstance(shown_view(second), TemplatesView)
    finally:
        usage.unregister_provider("test")


async def test_the_chosen_template_is_made_a_favourite_and_back(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    _add(library_db, session, "Rules")
    await reload_catalog(session)
    assert session.catalog is not None
    session.picker.selected = session.catalog.entries[0].key

    await click_button(TemplatesView(session), translate(LANGUAGE, "builder.library.buttons.favourite"))
    assert session.catalog.entries[0].favourite is True

    await click_button(TemplatesView(session), translate(LANGUAGE, "builder.library.buttons.unfavourite"))
    assert session.catalog.entries[0].favourite is False


# ------------------------------------------------------------------ loading a template


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Catches what the screen starts to run in the background, instead of letting it run."""
    started = MagicMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "run_in_background", started)
    return started


async def test_loading_a_template_replaces_the_components_and_starts_afresh(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    _add(library_db, session, "Rules", "Rules!")
    session.active_item_id, session.active_selection[(None, TEXT)] = 5, 1
    (select,) = _selects(await _screen(session))

    interaction = await choose_value(select, select.options[0].value)

    (node,) = session.components
    assert node.content == "Rules!"
    assert session.active_template is not None
    assert session.active_template.name == "Rules"
    assert reread(session.active_item_id) is None
    assert session.active_selection == {}
    shown: Any = shown_view(interaction)
    assert t(LANGUAGE, "info.templates.loaded", count=1, name="Rules") in view_text(shown)
    assert shown.message is interaction.original_response.return_value
    assert session.active_view is shown
    background.assert_not_called()  # no media to check
    assert (USER, "container", session.active_template.key.id) in library_db.states  # it counts as used now


async def test_a_template_with_components_that_cannot_be_rebuilt_warns_about_them(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    library_db.add_container("Broken", components=[{"kind": "text_display", "content": "Fine"}, {"kind": "nonsense"}])
    (select,) = _selects(await _screen(session))

    interaction = await choose_value(select, select.options[0].value)

    assert t(LANGUAGE, "info.templates.broken_components", count=1) in view_text(shown_view(interaction))
    assert len(session.components) == 1


async def test_a_template_that_has_been_deleted_meanwhile_just_shows_the_list_again(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    template_id = _add(library_db, session)
    before = list(session.components)
    (select,) = _selects(await _screen(session))
    del library_db.rows[("container", template_id)]  # deleted somewhere else

    interaction = await choose_value(select, select.options[0].value)

    assert isinstance(shown_view(interaction), TemplatesView)
    assert session.components == before
    assert "Template Not Found" in view_text(shown_view(interaction))


async def test_the_template_of_somebody_else_cannot_be_loaded(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    other = library_db.add_container("Secret", user_id=999)
    await reload_catalog(session)
    assert session.catalog is not None
    assert session.catalog.entries == []  # it is not even listed
    info = await library_db.get_info("container", other)
    assert info is not None
    session.catalog.entries.append(service.entry_of(info))  # but suppose a click names it anyway
    before = list(session.components)
    (select,) = _selects(TemplatesView(session))

    interaction = await choose_value(select, select.options[0].value)

    assert session.components == before and "Template Not Found" in view_text(shown_view(interaction))


async def test_the_media_of_a_loaded_template_is_checked_in_the_background(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    gallery = ComponentNode(id=session.new_id(), kind=GALLERY, gallery_items=[GalleryItem(media_url=MEDIA)])
    library_db.add_container("Pics", icon="🖼️", components=_data(session, gallery))
    (select,) = _selects(await _screen(session))

    await choose_value(select, select.options[0].value)

    background.assert_called_once()
    background.call_args_list[-1].args[0].close()  # it is only the check that was started, which these tests run themselves


# ------------------------------------------------------------------ the check of the media in the background


async def _check(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch, *, broken: list[str], still_shown: bool = True
) -> tuple[MagicMock, TemplatesView]:
    """Run the check of one loaded template, with `broken` as the links that turned out dead."""
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "unreachable_image_urls", AsyncMock(return_value=broken))
    interaction = make_interaction()
    interaction.edit_original_response = AsyncMock()
    origin = TemplatesView(session)
    session.active_view = origin if still_shown else None

    await _flag_unreachable_media(interaction, origin, name="Pics", count=2, dropped=0, urls=[MEDIA])
    return interaction, origin


async def test_dead_links_replace_the_status_of_the_screen_that_is_still_open(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction, origin = await _check(session, monkeypatch, broken=[MEDIA])

    refreshed = interaction.edit_original_response.await_args_list[-1].kwargs["view"]
    assert t(LANGUAGE, "info.templates.broken_links", count=1) in view_text(refreshed)
    assert refreshed.message is interaction.original_response.return_value
    assert session.active_view is refreshed and refreshed is not origin


async def test_links_that_all_work_leave_the_screen_alone(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction, _ = await _check(session, monkeypatch, broken=[])

    interaction.edit_original_response.assert_not_awaited()


async def test_a_screen_the_user_has_left_is_not_touched(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction, _ = await _check(session, monkeypatch, broken=[MEDIA], still_shown=False)

    interaction.edit_original_response.assert_not_awaited()


@pytest.mark.parametrize("failure", [NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone"), OSError("offline")])
async def test_a_message_or_network_that_cannot_be_reached_does_not_break_the_check(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "unreachable_image_urls", AsyncMock(side_effect=failure))
    origin = TemplatesView(session)

    await _flag_unreachable_media(make_interaction(), origin, name="Pics", count=2, dropped=0, urls=[MEDIA])

    assert "background media-link check failed" in caplog.text


# ------------------------------------------------------------------ the modal that saves a template


def _interaction_in_guild() -> MagicMock:
    interaction = make_interaction()
    interaction.guild = MagicMock(emojis=[])
    return interaction


def test_the_modal_starts_empty_for_a_message_that_is_not_from_a_template(session: ContainerBuilderSession) -> None:
    modal = SaveTemplateModal(session)

    assert modal.name_input.default is None
    assert modal.icon_input.default is None


async def test_the_modal_starts_with_the_template_that_is_loaded(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_container("Rules", icon="📜")
    await reload_catalog(session)
    assert session.catalog is not None
    session.active_template = session.catalog.entries[0]

    modal = SaveTemplateModal(session)

    assert (modal.name_input.default, modal.icon_input.default) == ("Rules", "📜")


async def test_a_template_is_saved_with_the_components_of_the_message(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name=" Rules ", icon="🎉").on_submit(interaction)

    ((kind, _), row) = next(iter(library_db.rows.items()))
    assert kind == "container" and (row["name"], row["icon"]) == ("Rules", "🎉")
    assert row["components"][0]["kind"] == "text_display" and (row["user_id"], row["guild_id"]) == (2, 0)
    assert session.active_template is not None
    assert session.active_template.name == "Rules"
    assert t(LANGUAGE, "info.templates.saved", count=1, name="Rules") in view_text(shown_view(interaction))


async def test_without_an_icon_the_default_one_is_used(session: ContainerBuilderSession, library_db: FakeLibraryDb) -> None:
    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(_interaction_in_guild())

    assert next(iter(library_db.rows.values()))["icon"] == DEFAULT_TEMPLATE_ICON


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_the_variables_of_the_texts_are_pointed_out_after_saving(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    session.components[0].content = "Hi {user.name}"
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(interaction)

    assert "`{user.name}`" in view_text(shown_view(interaction))


async def test_an_icon_that_is_no_emoji_is_refused(session: ContainerBuilderSession, library_db: FakeLibraryDb) -> None:
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules", icon="nope").on_submit(interaction)

    assert library_db.rows == {} and ts(LANGUAGE, "errors.invalid_icon") in view_text(shown_view(interaction))


async def test_a_message_without_content_is_not_saved(session: ContainerBuilderSession, library_db: FakeLibraryDb) -> None:
    session.components.clear()
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(interaction)

    assert library_db.rows == {} and t(LANGUAGE, "errors.nothing_to_save") in view_text(shown_view(interaction))


async def test_a_new_template_is_refused_when_the_library_is_full(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 2)
    _add(library_db, session, "One")
    _add(library_db, session, "Two")
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Three").on_submit(interaction)

    assert len(library_db.rows) == 2 and "Too Many Templates" in view_text(shown_view(interaction))


async def test_an_existing_template_can_be_overwritten_even_when_the_limit_is_reached(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 2)
    _add(library_db, session, "One")
    _add(library_db, session, "Two", "old")

    asked = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="two").on_submit(asked)
    await click_button(shown_view(asked), translate(LANGUAGE, "builder.library.overwrite.confirm"))

    assert len(library_db.rows) == 2


async def test_a_template_is_not_replaced_before_it_is_asked_for(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    template = _add(library_db, session, "Rules", "old")
    session.components = [_text(session, "new")]
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name=" RULES ").on_submit(interaction)  # the case does not matter

    question = view_text(shown_view(interaction))
    assert translate(LANGUAGE, "builder.library.overwrite.title") in question
    assert translate(LANGUAGE, "builder.library.overwrite.ask", name="RULES") in question
    assert library_db.rows[("container", template)]["components"][0]["content"] == "old"  # nothing is touched yet


async def test_after_the_answer_the_template_is_replaced_and_the_list_shows_what_was_saved(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    template = _add(library_db, session, "Rules", "old")
    session.components = [_text(session, "new")]
    asked = _interaction_in_guild()
    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(asked)

    answered = await click_button(shown_view(asked), translate(LANGUAGE, "builder.library.overwrite.confirm"))

    assert library_db.rows[("container", template)]["components"][0]["content"] == "new" and len(library_db.rows) == 1
    assert t(LANGUAGE, "info.templates.saved", count=1, name="Rules") in view_text(shown_view(answered))
    assert isinstance(shown_view(answered), TemplatesView)


async def test_a_template_stays_as_it_is_when_the_question_is_answered_with_cancel(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    template = _add(library_db, session, "Rules", "old")
    session.components = [_text(session, "new")]
    asked = _interaction_in_guild()
    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(asked)

    answered = await click_button(shown_view(asked), translate(LANGUAGE, "builder.library.overwrite.cancel"))

    assert library_db.rows[("container", template)]["components"][0]["content"] == "old"
    assert isinstance(shown_view(answered), TemplatesView)  # back at the list


async def test_a_name_that_only_the_other_kind_has_is_no_reason_to_ask(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_embed("Rules")  # an embed template of that name is another template than a container template
    session.components = [_text(session, "new")]
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(interaction)

    assert len(library_db.rows) == 2
    assert isinstance(shown_view(interaction), TemplatesView)  # saved at once


async def test_a_server_template_is_saved_for_the_server_by_those_who_manage_it(
    session: ContainerBuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session.slashcmd_author, "guild_permissions", Permissions(manage_guild=True))

    await filled_save_modal(SaveTemplateModal, session, name="Rules", scope="server").on_submit(_interaction_in_guild())

    (row,) = library_db.rows.values()
    assert (row["user_id"], row["guild_id"]) == (0, GUILD)


async def test_a_server_template_is_refused_for_everybody_else(
    session: ContainerBuilderSession, library_db: FakeLibraryDb
) -> None:
    assert SaveTemplateModal(session).fields.scope_select is None  # they are not even asked
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules", scope="server").on_submit(interaction)

    assert library_db.rows == {} and "Missing Permission" in view_text(shown_view(interaction))
