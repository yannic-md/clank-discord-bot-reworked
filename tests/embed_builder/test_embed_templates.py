from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, Embed, NotFound, Permissions
from discord.ui import Button, Select

from core.discord_api.limits import MAX_SELECT_ITEMS
from core.i18n.translator import translate
from features.misc.builder.embed.modals.templates import SaveTemplateModal
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.templates import EmbedTemplate
from features.misc.builder.embed.views import templates as screen_module
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.templates import TemplatesView, saved_status_embed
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
    make_interaction,
    shown_view,
)
from tests.library_support import GUILD, USER, FakeLibraryDb, FakeUsageProvider, catalog_of
from tests.shared_support import filled_save_modal, reread

IMAGE = "https://cdn.example/a.png"


def _tr(key: str, **kwargs: Any) -> str:
    return translate(LANGUAGE, key, **kwargs)


def _buttons(view: AnyView) -> dict[str, Button]:
    return {str(b.label): b for b in view.walk_children() if isinstance(b, Button)}


def _last_embed(interaction: MagicMock) -> Embed:
    return interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1]


def _description(interaction: MagicMock) -> str:
    """The text of the last embed the screen showed."""
    return _last_embed(interaction).description or ""


async def _screen(session: BuilderSession) -> TemplatesView:
    """The template screen as the main screen opens it: with the templates of the user loaded."""
    await reload_catalog(session)
    return TemplatesView(session)


def _selects(view: TemplatesView) -> list[Select]:
    return [child for child in children_of(view, Select) if str(child.custom_id).startswith("embed:templates:tpl_select")]


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Catches what the screen starts to run in the background, instead of letting it run."""
    started = MagicMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "run_in_background", started)
    return started


# ------------------------------------------------------------------ what the screen shows


def test_a_saved_template_is_confirmed_in_green_and_a_warning_about_its_variables_is_orange() -> None:
    assert saved_status_embed(SaveStatus("Saved", warning=False)).colour == Colour.green()
    assert saved_status_embed(SaveStatus("Saved, but", warning=True)).colour == Colour.orange()


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_without_templates_there_is_nothing_to_choose_or_delete(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    view = await _screen(session)

    (select,) = _selects(view)
    assert select.disabled is True and select.placeholder == translate(LANGUAGE, "builder.library.picker.empty")
    assert _buttons(view)[_tr("builder.buttons.template_delete")].disabled is True


async def test_only_the_embed_templates_are_listed(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    library_db.add_container("Rules")

    view = await _screen(session)

    (select,) = _selects(view)
    assert [option.label for option in select.options] == ["Welcome"]


async def test_more_than_25_templates_get_more_dropdowns_instead_of_being_cut_off(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    for number in range(MAX_SELECT_ITEMS * 2 + 5):
        library_db.add_embed(f"T{number:03}")

    view = await _screen(session)

    selects = _selects(view)
    assert [len(select.options) for select in selects] == [MAX_SELECT_ITEMS, MAX_SELECT_ITEMS, 5]
    assert len({select.custom_id for select in selects}) == 3  # every dropdown has an id of its own
    listed = [option.label for select in selects for option in select.options]
    assert listed == sorted(listed) and len(set(listed)) == MAX_SELECT_ITEMS * 2 + 5


async def test_the_screen_keeps_within_the_five_rows_of_a_message(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_folder("Welcome")
    for number in range(200):
        library_db.add_embed(f"T{number:03}")

    view = await _screen(session)

    rows = [row for child in view.children if (row := child.row) is not None]  # (`row` is a property: no narrowing)
    assert max(rows) <= 4
    assert len(_selects(view)) == 2  # the folders and the buttons take two rows
    assert "1/" in " ".join(str(b.label) for b in _buttons(view).values())  # there are more pages


def _labels(view: TemplatesView, row: int) -> list[str]:
    """The labels of the buttons in a row of the screen."""
    buttons = [child for child in view.walk_children() if isinstance(child, Button)]
    return [str(button.label) for button in buttons if button.row == row]


async def test_the_buttons_are_in_two_rows_above_the_dropdowns(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")
    for number in range(120):
        library_db.add_embed(f"T{number:03}")

    view = await _screen(session)

    assert _labels(view, 0) == [
        _tr("builder.buttons.back"),
        _tr("builder.buttons.template_save"),
        _tr("builder.buttons.template_delete"),
        _tr("builder.library.buttons.import"),  # (the export takes its place once a template is chosen)
    ]
    assert _labels(view, 1) == [
        _tr("builder.library.picker.search"),
        _tr("builder.library.buttons.favourite"),
        "1/3",  # the pages come after them
        _tr("builder.library.picker.next"),
    ]
    assert [(child.row, child.custom_id.rsplit(":", 1)[-1]) for child in children_of(view, Select)] == [
        (2, "tpl_folder"),
        (3, "tpl_select_0"),
        (4, "tpl_select_1"),
    ]


async def test_without_pages_the_second_row_has_the_search_and_the_favourite_only(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_embed("Welcome")

    view = await _screen(session)

    assert _labels(view, 1) == [_tr("builder.library.picker.search"), _tr("builder.library.buttons.favourite")]
    assert [child.row for child in children_of(view, Select)] == [2]  # the dropdown follows in the third row


async def test_turning_the_page_shows_the_screen_again_with_the_next_templates(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    for number in range(200):
        library_db.add_embed(f"T{number:03}")
    view = await _screen(session)

    interaction = await click_button(view, translate(LANGUAGE, "builder.library.picker.next"))

    assert session.picker.page == 1
    assert isinstance(shown_view(interaction), TemplatesView)
    assert _selects(shown_view(interaction))[0].options[0].label == "T075"  # the screen holds three dropdowns of 25


async def test_the_loaded_template_is_selected(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    template_id = library_db.add_embed("Rules")
    await reload_catalog(session)
    entry = catalog_of(session).entries[0]
    session.picker.selected = entry.key

    view = TemplatesView(session)

    assert _buttons(view)[_tr("builder.buttons.template_delete")].disabled is False
    assert [option.default for option in _selects(view)[0].options] == [True] and entry.key.id == template_id


@pytest.mark.usefixtures("library_db")
async def test_a_status_is_shown_below_the_info(session: BuilderSession) -> None:
    view = TemplatesView(session, status_embed=Embed(description="Done"))

    assert [embed.description for embed in view.embeds][-1] == "Done"


# ------------------------------------------------------------------ the buttons


@pytest.mark.usefixtures("library_db")
async def test_back_leads_to_the_main_screen(session: BuilderSession) -> None:
    interaction = await click_button(await _screen(session), _tr("builder.buttons.back"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


@pytest.mark.usefixtures("library_db")
async def test_saving_opens_the_modal(session: BuilderSession) -> None:
    interaction = await click_button(await _screen(session), _tr("builder.buttons.template_save"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], SaveTemplateModal)


async def test_the_loaded_template_is_deleted_and_the_list_is_read_again(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_embed("Rules")
    library_db.add_embed("Welcome")
    await reload_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key
    deleted = session.picker.selected

    interaction = await click_button(TemplatesView(session), _tr("builder.buttons.template_delete"))

    assert [entry.name for entry in catalog_of(session).entries] == ["Welcome"]
    assert reread(session.picker.selected) is None
    assert deleted not in [e.key for e in catalog_of(session).entries]
    assert isinstance(shown_view(interaction), TemplatesView)


async def test_a_template_that_is_still_used_is_only_deleted_after_a_warning(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    template_id = library_db.add_embed("Rules")
    await reload_catalog(session)
    key = catalog_of(session).entries[0].key
    session.picker.selected = key
    await library_db.record_usage("embed", template_id, GUILD, "test", "place:1")
    usage.register_provider(FakeUsageProvider())
    try:
        first = await click_button(TemplatesView(session), _tr("builder.buttons.template_delete"))
        assert len(library_db.rows) == 1  # still there
        assert "A button" in _description(first) or "A button" in str(first.response.edit_message.await_args_list)

        second = await click_button(TemplatesView(session), _tr("builder.buttons.template_delete"))
        assert library_db.rows == {}
        assert isinstance(shown_view(second), TemplatesView)
    finally:
        usage.unregister_provider("test")


async def test_the_chosen_template_is_made_a_favourite_and_back(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Rules")
    await reload_catalog(session)
    session.picker.selected = catalog_of(session).entries[0].key
    label = translate(LANGUAGE, "builder.library.buttons.favourite")

    await click_button(TemplatesView(session), label)
    assert catalog_of(session).entries[0].favourite is True

    await click_button(TemplatesView(session), translate(LANGUAGE, "builder.library.buttons.unfavourite"))
    assert catalog_of(session).entries[0].favourite is False


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_without_a_chosen_template_the_favourite_and_delete_buttons_are_off(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    view = await _screen(session)

    assert _buttons(view)[translate(LANGUAGE, "builder.library.buttons.favourite")].disabled is True


# ------------------------------------------------------------------ loading a template


async def test_loading_a_template_replaces_the_message_and_starts_afresh(
    session: BuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    library_db.add_embed("Rules", content="Rules!", embeds=[dict(Embed(title="Rules").to_dict())])
    session.content, session.active_embed_index = "Old", 3
    view = await _screen(session)
    (select,) = _selects(view)

    interaction = await choose_value(select, select.options[0].value)

    assert session.content == "Rules!"
    assert session.active_template is not None
    assert session.active_embed_index == 0
    assert session.active_template.name == "Rules"
    assert [embed.title for embed in session.embeds] == ["Rules"]
    shown = shown_view(interaction)
    assert _last_embed(interaction).description == _tr("builder.embed.info.templates.loaded", count=1, name="Rules")
    assert shown.message is interaction.original_response.return_value and session.active_view is shown
    background.assert_not_called()  # no images to check
    assert (USER, "embed", session.active_template.key.id) in library_db.states  # it counts as used now


async def test_the_buttons_of_a_template_are_restored(
    session: BuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    link: dict[str, object] = {"kind": "link", "label": "Docs", "url": "https://example.com"}
    library_db.add_embed("Rules", rows=[[link]])
    (select,) = _selects(await _screen(session))

    await choose_value(select, select.options[0].value)

    assert [len(row) for row in session.button_rows] == [1]


async def test_a_template_with_embeds_that_could_not_be_rebuilt_warns_about_them(
    session: BuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    embeds: list[dict[str, object]] = [{"title": "Fine"}, {"author": "not a dict"}, {"fields": "not a list"}]
    library_db.add_embed("Broken", embeds=embeds)
    (select,) = _selects(await _screen(session))

    interaction = await choose_value(select, select.options[0].value)

    assert _last_embed(interaction).description == _tr("builder.embed.info.templates.broken_embeds", count=2)
    assert _last_embed(interaction).colour == Colour.orange()


async def test_a_template_that_has_been_deleted_meanwhile_just_shows_the_list_again(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    template_id = library_db.add_embed("Rules")
    (select,) = _selects(await _screen(session))
    del library_db.rows[("embed", template_id)]  # deleted somewhere else
    session.content = "Kept"

    interaction = await choose_value(select, select.options[0].value)

    assert isinstance(shown_view(interaction), TemplatesView)
    assert session.content == "Kept"
    assert "Template Not Found" in _description(interaction)


async def test_the_template_of_somebody_else_cannot_be_loaded(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    other = library_db.add_embed("Secret", user_id=999, content="secret")
    await reload_catalog(session)
    assert session.catalog is not None
    assert session.catalog.entries == []  # it is not even listed
    info = await library_db.get_info("embed", other)
    assert info is not None
    session.catalog.entries.append(service.entry_of(info))  # but suppose a click names it anyway
    (select,) = _selects(TemplatesView(session))

    interaction = await choose_value(select, select.options[0].value)

    assert session.content != "secret" and "Template Not Found" in _description(interaction)


async def test_the_images_of_a_loaded_template_are_checked_in_the_background(
    session: BuilderSession, library_db: FakeLibraryDb, background: MagicMock
) -> None:
    library_db.add_embed("Pics", embeds=[dict(Embed(title="Pics").set_image(url=IMAGE).to_dict())])
    (select,) = _selects(await _screen(session))

    await choose_value(select, select.options[0].value)

    background.assert_called_once()
    background.call_args_list[-1].args[0].close()  # it is only the check that was started, which these tests run themselves


# ------------------------------------------------------------------ the check of the images in the background


def _template(name: str = "Pics") -> EmbedTemplate:
    return EmbedTemplate(name, "📜", "Rules!", [Embed(title=name)])


async def _check(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch, *, broken: list[str], still_shown: bool = True
) -> tuple[MagicMock, TemplatesView]:
    """Run the check of one loaded template, with `broken` as the links that turned out dead."""
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "unreachable_image_urls", AsyncMock(return_value=broken))
    interaction = make_interaction()
    interaction.edit_original_response = AsyncMock()
    origin = TemplatesView(session)
    session.active_view = origin if still_shown else None

    # noinspection PyProtectedMember
    await origin._flag_unreachable_images(interaction, origin, _template("Pics"), [IMAGE])
    return interaction, origin


async def test_dead_links_replace_the_status_of_the_screen_that_is_still_open(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction, origin = await _check(session, monkeypatch, broken=[IMAGE])

    sent = interaction.edit_original_response.await_args_list[-1].kwargs
    assert sent["embeds"][-1].description == _tr("builder.embed.info.templates.broken_links", count=1)
    assert sent["view"].message is interaction.original_response.return_value
    assert session.active_view is sent["view"] and sent["view"] is not origin


async def test_links_that_all_work_leave_the_screen_alone(session: BuilderSession, monkeypatch: pytest.MonkeyPatch) -> None:
    interaction, _ = await _check(session, monkeypatch, broken=[])

    interaction.edit_original_response.assert_not_awaited()


async def test_a_screen_the_user_has_left_is_not_touched(session: BuilderSession, monkeypatch: pytest.MonkeyPatch) -> None:
    interaction, _ = await _check(session, monkeypatch, broken=[IMAGE], still_shown=False)

    interaction.edit_original_response.assert_not_awaited()


@pytest.mark.parametrize("failure", [NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone"), OSError("offline")])
async def test_a_message_or_network_that_cannot_be_reached_does_not_break_the_check(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "unreachable_image_urls", AsyncMock(side_effect=failure))
    origin = TemplatesView(session)

    await origin._flag_unreachable_images(make_interaction(), origin, _template(), [IMAGE])

    assert "background image-link check failed" in caplog.text


# ------------------------------------------------------------------ the modal that saves a template


def _interaction_in_guild() -> MagicMock:
    interaction = make_interaction()
    interaction.guild = MagicMock(emojis=[])
    return interaction


def test_the_modal_starts_empty_for_a_message_that_is_not_from_a_template(session: BuilderSession) -> None:
    modal = SaveTemplateModal(session)

    assert modal.name_input.default is None
    assert modal.icon_input.default is None


async def test_the_modal_starts_with_the_template_that_is_loaded(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Rules", icon="📜")
    await reload_catalog(session)
    session.active_template = catalog_of(session).entries[0]

    modal = SaveTemplateModal(session)

    assert (modal.name_input.default, modal.icon_input.default) == ("Rules", "📜")


async def test_a_template_is_saved_with_the_text_and_the_filled_embeds_of_the_message(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    session.content = "Hello"
    session.embeds[0].title = "Title"
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name=" Rules ", icon="🎉").on_submit(interaction)

    ((kind, _), row) = next(iter(library_db.rows.items()))
    assert kind == "embed" and (row["name"], row["icon"], row["content"]) == ("Rules", "🎉", "Hello")
    assert row["embeds"][0]["title"] == "Title"
    assert (row["user_id"], row["guild_id"]) == (session.slashcmd_author_id, 0)  # a personal template
    assert session.active_template is not None
    assert session.active_template.name == "Rules"
    assert _tr("builder.embed.info.templates.saved", count=1, name="Rules") in _description(interaction)


async def test_without_an_icon_the_default_one_is_used(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    session.embeds[0].title = "Title"

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(_interaction_in_guild())

    assert next(iter(library_db.rows.values()))["icon"] == DEFAULT_TEMPLATE_ICON


async def test_an_icon_that_is_no_emoji_is_refused(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules", icon="nope").on_submit(interaction)

    assert library_db.rows == {} and _last_embed(interaction).description == _tr("builder.errors.invalid_icon")


async def test_a_new_template_is_refused_when_the_library_is_full(
    session: BuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 2)
    library_db.add_embed("One")
    library_db.add_embed("Two")
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Three").on_submit(interaction)

    assert len(library_db.rows) == 2 and "Too Many Templates" in _description(interaction)


async def test_an_existing_template_can_be_overwritten_even_when_the_limit_is_reached(
    session: BuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 2)
    library_db.add_embed("One")
    library_db.add_embed("Two", content="old")
    session.content = "new"
    session.embeds[0].title = "Title"

    asked = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="two").on_submit(asked)
    await click_button(shown_view(asked), _tr("builder.library.overwrite.confirm"))

    assert len(library_db.rows) == 2 and "new" in [row["content"] for row in library_db.rows.values()]


async def test_a_template_is_not_replaced_before_it_is_asked_for(session: BuilderSession, library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("Rules", content="old")
    session.content = "new"
    session.embeds[0].title = "Title"
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name=" RULES ").on_submit(interaction)  # the case does not matter

    question = _last_embed(interaction)
    assert question.title == _tr("builder.library.overwrite.title")
    assert question.description == _tr("builder.library.overwrite.ask", name="RULES")
    assert library_db.rows[("embed", template)]["content"] == "old"  # nothing is touched until it is answered
    labels = {str(button.label) for button in shown_view(interaction).children if isinstance(button, Button)}
    assert labels == {_tr("builder.library.overwrite.confirm"), _tr("builder.library.overwrite.cancel")}


async def test_after_the_answer_the_template_is_replaced_and_the_list_shows_what_was_saved(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    template = library_db.add_embed("Rules", content="old")
    session.content = "new"
    session.embeds[0].title = "Title"
    asked = _interaction_in_guild()
    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(asked)

    answered = await click_button(shown_view(asked), _tr("builder.library.overwrite.confirm"))

    assert library_db.rows[("embed", template)]["content"] == "new" and len(library_db.rows) == 1
    assert _tr("builder.embed.info.templates.saved", count=1, name="Rules") in _description(answered)
    assert isinstance(shown_view(answered), TemplatesView)
    assert session.active_template is not None


async def test_a_template_stays_as_it_is_when_the_question_is_answered_with_cancel(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    template = library_db.add_embed("Rules", content="old")
    session.content = "new"
    session.embeds[0].title = "Title"
    asked = _interaction_in_guild()
    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(asked)

    answered = await click_button(shown_view(asked), _tr("builder.library.overwrite.cancel"))

    assert library_db.rows[("embed", template)]["content"] == "old"
    assert isinstance(shown_view(answered), TemplatesView)  # back at the list


async def test_a_name_that_only_the_other_kind_or_the_server_has_is_no_reason_to_ask(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    library_db.add_container("Rules")  # a container template of that name is another template than an embed template
    library_db.add_server_embed("Rules")  # and so is one of the server
    session.embeds[0].title = "Title"
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(interaction)

    assert len(library_db.rows) == 3
    assert isinstance(shown_view(interaction), TemplatesView)  # saved at once


def test_the_question_has_its_own_buttons_that_survive_no_restart(session: BuilderSession) -> None:
    from features.misc.builder.embed.views.overwrite import OverwriteView

    view = OverwriteView(session, "Rules", on_confirm=AsyncMock(), on_cancel=AsyncMock())

    assert [button.custom_id for button in view.children if isinstance(button, Button)] == [
        "embed:overwrite:overwrite_confirm",
        "embed:overwrite:overwrite_cancel",
    ]


@pytest.mark.usefixtures("library_db")
@pytest.mark.usefixtures("library_db")
async def test_the_variables_of_the_texts_are_pointed_out_after_saving(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    session.embeds[0].description = "Hi {user.name}"
    interaction = _interaction_in_guild()

    await filled_save_modal(SaveTemplateModal, session, name="Rules").on_submit(interaction)

    assert "`{user.name}`" in _description(interaction)


async def test_a_template_of_the_server_can_only_be_saved_by_those_who_manage_it(
    session: BuilderSession, library_db: FakeLibraryDb
) -> None:
    session.embeds[0].title = "Title"
    interaction = _interaction_in_guild()

    # the modal offers no choice of owner to somebody who may not manage the server
    modal = filled_save_modal(SaveTemplateModal, session, name="Rules", scope="server")
    assert modal.fields.scope_select is not None  # the test put one in; the real modal has none
    await modal.on_submit(interaction)

    assert library_db.rows == {} and "Missing Permission" in _description(interaction)
    assert SaveTemplateModal(session).fields.scope_select is None


async def test_a_server_template_is_saved_for_the_server(
    session: BuilderSession, library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session.slashcmd_author, "guild_permissions", Permissions(manage_guild=True))
    session.embeds[0].title = "Title"

    await filled_save_modal(SaveTemplateModal, session, name="Rules", scope="server").on_submit(_interaction_in_guild())

    (row,) = library_db.rows.values()
    assert (row["user_id"], row["guild_id"]) == (0, GUILD)
