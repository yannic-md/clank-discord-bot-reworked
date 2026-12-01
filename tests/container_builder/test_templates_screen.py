from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, NotFound
from discord.ui import Container, Select

from core.discord_api.limits import MAX_SELECT_ITEMS
from features.misc.builder.container.modals import templates as modal_module
from features.misc.builder.container.modals.templates import SaveTemplateModal
from features.misc.builder.container.models import ComponentKind, ComponentNode, ContainerTemplate, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.container.views import templates as screen_module
from features.misc.builder.container.views.gui import MainView

# noinspection PyProtectedMember
from features.misc.builder.container.views.templates import (
    TemplatesView,
    _flag_unreachable_media,
    saved_status_box,
    template_status_box,
)
from features.misc.builder.interactive.outgoing.template_text import SaveStatus
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    choose_value,
    click_button,
    find_button,
    make_interaction,
    shown_view,
    text_of,
    view_text,
)
from tests.shared_support import fake_template_store, filled_save_modal

TEXT, BOX, GALLERY = ComponentKind.TEXT_DISPLAY, ComponentKind.CONTAINER, ComponentKind.MEDIA_GALLERY
MEDIA = "https://cdn.example/a.png"


def _text(session: ContainerBuilderSession, content: str) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=TEXT, content=content)


def _data(session: ContainerBuilderSession, *nodes: ComponentNode) -> list[dict[str, object]]:
    return [node_to_data(node, session.library) for node in nodes]


def _template(session: ContainerBuilderSession, name: str = "Rules", content: str = "Rules!") -> ContainerTemplate:
    return ContainerTemplate(name, "📜", _data(session, _text(session, content)))


def _status_boxes(view: object) -> list[Container]:
    return [child for child in view.children if isinstance(child, Container)]  # type: ignore[attr-defined]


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


def test_without_templates_there_is_nothing_to_choose_or_delete(session: ContainerBuilderSession) -> None:
    view = TemplatesView(session)
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == ts(LANGUAGE, "placeholders.templates_empty")
    assert find_button(view, ts(LANGUAGE, "buttons.template_delete")).disabled is True
    assert t(LANGUAGE, "info.templates.title") in view_text(view)


def test_the_templates_are_listed_and_the_loaded_one_is_selected(session: ContainerBuilderSession) -> None:
    session.templates = [_template(session, "Rules"), _template(session, "Welcome")]
    session.active_template_name = "Welcome"
    view = TemplatesView(session)
    (select,) = children_of(view, Select)

    assert [(option.value, option.default) for option in select.options] == [("Rules", False), ("Welcome", True)]
    assert select.disabled is False and select.placeholder == ts(LANGUAGE, "placeholders.templates_select")
    assert find_button(view, ts(LANGUAGE, "buttons.template_delete")).disabled is False


def test_deleting_needs_a_template_that_is_loaded(session: ContainerBuilderSession) -> None:
    session.templates = [_template(session)]

    assert find_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete")).disabled is True


def test_no_more_templates_are_listed_than_a_dropdown_holds(session: ContainerBuilderSession) -> None:
    session.templates = [_template(session, f"T{number}") for number in range(MAX_SELECT_ITEMS + 5)]

    (select,) = children_of(TemplatesView(session), Select)

    assert len(select.options) == MAX_SELECT_ITEMS


def test_a_status_and_an_error_are_shown(session: ContainerBuilderSession) -> None:
    status = Container(saved_status_box(SaveStatus("All saved", warning=False)).children[0])

    text = view_text(TemplatesView(session, status=status, error="Oops"))

    assert "All saved" in text and "Oops" in text


# ------------------------------------------------------------------ the buttons


async def test_back_leads_to_the_main_screen(session: ContainerBuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MainView)


async def test_saving_opens_the_modal(session: ContainerBuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_save"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], SaveTemplateModal)


async def test_deleting_without_a_loaded_template_is_refused(session: ContainerBuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete"))

    assert ts(LANGUAGE, "errors.no_template_selected") in view_text(shown_view(interaction))


async def test_the_loaded_template_is_deleted_and_the_list_is_read_again(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    remaining = [_template(session, "Welcome")]
    delete, load = AsyncMock(), AsyncMock(return_value=remaining)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "delete_user_template", delete)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "load_user_templates", load)
    session.templates = [_template(session, "Rules"), remaining[0]]
    session.active_template_name = "Rules"

    interaction = await click_button(TemplatesView(session), ts(LANGUAGE, "buttons.template_delete"))

    delete.assert_awaited_once_with(session.slashcmd_author_id, "Rules")
    assert session.templates == remaining and session.active_template_name is None
    assert isinstance(shown_view(interaction), TemplatesView)


# ------------------------------------------------------------------ loading a template


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Catches what the screen starts to run in the background, instead of letting it run."""
    started = MagicMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "run_in_background", started)
    return started


async def test_loading_a_template_replaces_the_components_and_starts_afresh(
    session: ContainerBuilderSession, background: MagicMock
) -> None:
    session.templates = [_template(session, "Rules", "Rules!")]
    session.active_item_id, session.active_selection[(None, TEXT)] = 5, 1
    (select,) = children_of(TemplatesView(session), Select)

    interaction = await choose_value(select, "Rules")

    (node,) = session.components
    assert node.content == "Rules!" and session.active_template_name == "Rules"
    assert session.active_item_id is None and session.active_selection == {}
    shown = shown_view(interaction)
    assert t(LANGUAGE, "info.templates.loaded", count=1, name="Rules") in view_text(shown)
    assert session.active_view is shown and shown.message is interaction.original_response.return_value
    background.assert_not_called()  # no media to check


async def test_a_template_with_components_that_cannot_be_rebuilt_warns_about_them(
    session: ContainerBuilderSession, background: MagicMock
) -> None:
    session.templates = [
        ContainerTemplate("Broken", "📜", [{"kind": "text_display", "content": "Fine"}, {"kind": "nonsense"}])
    ]
    (select,) = children_of(TemplatesView(session), Select)

    interaction = await choose_value(select, "Broken")

    assert t(LANGUAGE, "info.templates.broken_components", count=1) in view_text(shown_view(interaction))
    assert len(session.components) == 1


async def test_a_template_that_has_been_deleted_meanwhile_just_shows_the_list_again(
    session: ContainerBuilderSession,
) -> None:
    session.templates = [_template(session)]
    before = list(session.components)
    (select,) = children_of(TemplatesView(session), Select)
    session.templates = []  # deleted somewhere else

    interaction = await choose_value(select, "Rules")

    assert isinstance(shown_view(interaction), TemplatesView) and session.components == before


async def test_the_media_of_a_loaded_template_is_checked_in_the_background(
    session: ContainerBuilderSession, background: MagicMock
) -> None:
    gallery = ComponentNode(id=session.new_id(), kind=GALLERY, gallery_items=[GalleryItem(media_url=MEDIA)])
    session.templates = [ContainerTemplate("Pics", "🖼️", _data(session, gallery))]
    (select,) = children_of(TemplatesView(session), Select)

    await choose_value(select, "Pics")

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


def _modal(session: ContainerBuilderSession, *, name: str = "Rules", icon: str = "") -> SaveTemplateModal:
    return filled_save_modal(SaveTemplateModal, session, name=name, icon=icon)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    return fake_template_store(monkeypatch, modal_module)


def test_the_modal_starts_empty_for_a_message_that_is_not_from_a_template(session: ContainerBuilderSession) -> None:
    modal = SaveTemplateModal(session)

    assert modal.name_input.default is None and modal.icon_input.default is None


def test_the_modal_starts_with_the_template_that_is_loaded(session: ContainerBuilderSession) -> None:
    session.templates = [_template(session, "Rules"), _template(session, "Welcome")]
    session.templates[1] = ContainerTemplate("Welcome", "👋", [])
    session.active_template_name = "Welcome"

    modal = SaveTemplateModal(session)

    assert modal.name_input.default == "Welcome" and modal.icon_input.default == "👋"


async def test_a_template_is_saved_with_the_components_of_the_message(
    session: ContainerBuilderSession, stored: SimpleNamespace
) -> None:
    interaction = make_interaction()
    template = _template(session, "Rules", "Rules!")
    stored.existing = [template]

    await _modal(session, name="  Rules  ", icon="🔥").on_submit(interaction)

    saved = stored.save.await_args_list[-1].args
    assert saved[0] == session.slashcmd_author_id
    assert (saved[1].name, saved[1].icon) == ("Rules", "🔥") and len(saved[1].components) == 1
    assert session.active_template_name == "Rules" and session.templates == [template]
    shown = shown_view(interaction)
    assert isinstance(shown, TemplatesView)
    assert t(LANGUAGE, "info.templates.saved", count=1, name="Rules") in view_text(shown)


async def test_without_an_icon_the_default_one_is_used(session: ContainerBuilderSession, stored: SimpleNamespace) -> None:
    await _modal(session, icon="  ").on_submit(make_interaction())

    assert stored.save.await_args_list[-1].args[1].icon == DEFAULT_TEMPLATE_ICON


async def test_the_variables_of_the_texts_are_pointed_out_after_saving(
    session: ContainerBuilderSession, stored: SimpleNamespace
) -> None:
    session.components[:] = [_text(session, "Hi {user}, {typo}")]
    interaction = make_interaction()

    await _modal(session).on_submit(interaction)

    text = view_text(shown_view(interaction))
    assert "`{user}`" in text and "`{typo}`" in text
    assert _status_boxes(shown_view(interaction))[-1].accent_colour == Colour.orange()  # a typo is a warning


async def test_an_icon_that_is_no_emoji_is_refused(session: ContainerBuilderSession, stored: SimpleNamespace) -> None:
    interaction = make_interaction()

    await _modal(session, icon="not an emoji").on_submit(interaction)

    assert ts(LANGUAGE, "errors.invalid_icon") in view_text(shown_view(interaction))
    stored.save.assert_not_awaited()


async def test_a_message_without_content_is_not_saved(session: ContainerBuilderSession, stored: SimpleNamespace) -> None:
    session.components[:] = [ComponentNode(id=session.new_id(), kind=BOX)]  # an empty container is nothing
    interaction = make_interaction()

    await _modal(session).on_submit(interaction)

    assert t(LANGUAGE, "errors.nothing_to_save") in view_text(shown_view(interaction))
    stored.save.assert_not_awaited()


async def test_a_new_template_is_refused_when_the_user_has_as_many_as_a_dropdown_holds(
    session: ContainerBuilderSession, stored: SimpleNamespace
) -> None:
    stored.existing = [_template(session, f"T{number}") for number in range(MAX_SELECT_ITEMS)]
    interaction = make_interaction()

    await _modal(session, name="One more").on_submit(interaction)

    assert ts(LANGUAGE, "errors.template_limit", limit=MAX_SELECT_ITEMS) in view_text(shown_view(interaction))
    assert session.templates == stored.existing
    stored.save.assert_not_awaited()


async def test_an_existing_template_can_be_overwritten_even_when_the_limit_is_reached(
    session: ContainerBuilderSession, stored: SimpleNamespace
) -> None:
    stored.existing = [_template(session, f"T{number}") for number in range(MAX_SELECT_ITEMS)]

    await _modal(session, name="t3").on_submit(make_interaction())  # the same name, whatever its case

    stored.save.assert_awaited_once()
