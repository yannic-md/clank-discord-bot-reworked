from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, Embed, NotFound
from discord.ui import Button, Select

from core.discord_api.limits import MAX_SELECT_ITEMS
from core.i18n.translator import translate
from features.misc.builder.embed.modals import templates as modal_module
from features.misc.builder.embed.modals.templates import SaveTemplateModal
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.templates import EmbedTemplate
from features.misc.builder.embed.views import templates as screen_module
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.templates import TemplatesView, saved_status_embed
from features.misc.builder.interactive.outgoing.template_text import SaveStatus
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    choose_value,
    click_button,
    make_interaction,
    shown_view,
)
from tests.shared_support import fake_template_store, filled_save_modal

IMAGE = "https://cdn.example/a.png"


def _tr(key: str, **kwargs: Any) -> str:
    return translate(LANGUAGE, key, **kwargs)


def _template(name: str = "Rules", *, embeds: list[Embed] | None = None, **fields: object) -> EmbedTemplate:
    return EmbedTemplate(name, "📜", "Rules!", embeds if embeds is not None else [Embed(title="Rules")], **fields)  # type: ignore[arg-type]


def _buttons(view: object) -> dict[str, Button]:
    return {str(b.label): b for b in view.walk_children() if isinstance(b, Button)}  # type: ignore[attr-defined]


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _last_embed(interaction: MagicMock) -> Embed:
    return interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1]


# ------------------------------------------------------------------ what the screen shows


def test_a_saved_template_is_confirmed_in_green_and_a_warning_about_its_variables_is_orange() -> None:
    assert saved_status_embed(SaveStatus("Saved", warning=False)).colour == Colour.green()
    assert saved_status_embed(SaveStatus("Saved, but", warning=True)).colour == Colour.orange()


def test_without_templates_there_is_nothing_to_choose_or_delete(session: BuilderSession) -> None:
    view = TemplatesView(session)
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == _tr("builder.placeholders.templates_empty")
    assert _buttons(view)[_tr("builder.buttons.template_delete")].disabled is True
    assert view.embeds == [view.info_embed]


def test_the_templates_are_listed_and_the_loaded_one_is_selected(session: BuilderSession) -> None:
    session.templates = [_template("Rules"), _template("Welcome")]
    session.active_template_name = "Welcome"
    view = TemplatesView(session)
    (select,) = children_of(view, Select)

    assert [(option.value, option.default) for option in select.options] == [("Rules", False), ("Welcome", True)]
    assert select.disabled is False and select.placeholder == _tr("builder.placeholders.templates_select")
    assert _buttons(view)[_tr("builder.buttons.template_delete")].disabled is False


def test_deleting_needs_a_template_that_is_loaded(session: BuilderSession) -> None:
    session.templates = [_template()]

    assert _buttons(TemplatesView(session))[_tr("builder.buttons.template_delete")].disabled is True


def test_no_more_templates_are_listed_than_a_dropdown_holds(session: BuilderSession) -> None:
    session.templates = [_template(f"T{number}") for number in range(MAX_SELECT_ITEMS + 5)]

    (select,) = children_of(TemplatesView(session), Select)

    assert len(select.options) == MAX_SELECT_ITEMS


def test_a_status_is_shown_below_the_info(session: BuilderSession) -> None:
    status = Embed(description="All saved")

    assert TemplatesView(session, status_embed=status).embeds[-1] is status


# ------------------------------------------------------------------ the buttons


async def test_back_leads_to_the_main_screen(session: BuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), _tr("builder.buttons.back"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_saving_opens_the_modal(session: BuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), _tr("builder.buttons.template_save"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], SaveTemplateModal)


async def test_deleting_without_a_loaded_template_is_refused(session: BuilderSession) -> None:
    interaction = await click_button(TemplatesView(session), _tr("builder.buttons.template_delete"))

    assert _last_embed(interaction).description == _tr("builder.errors.no_template_selected")


async def test_the_loaded_template_is_deleted_and_the_list_is_read_again(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    remaining = [_template("Welcome")]
    delete, load = AsyncMock(), AsyncMock(return_value=remaining)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "delete_user_template", delete)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(screen_module, "load_user_templates", load)
    session.templates = [_template("Rules"), remaining[0]]
    session.active_template_name = "Rules"

    interaction = await click_button(TemplatesView(session), _tr("builder.buttons.template_delete"))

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


async def test_loading_a_template_replaces_the_message_and_starts_afresh(
    session: BuilderSession, background: MagicMock
) -> None:
    template = _template("Rules")
    session.templates = [template]
    session.content, session.active_embed_index = "Old", 3
    (select,) = children_of(TemplatesView(session), Select)

    interaction = await choose_value(select, "Rules")

    assert session.content == "Rules!" and session.active_template_name == "Rules" and session.active_embed_index == 0
    assert [embed.title for embed in session.embeds] == ["Rules"] and session.embeds[0] is not template.embeds[0]  # a copy
    shown = shown_view(interaction)
    assert _last_embed(interaction).description == _tr("builder.embed.info.templates.loaded", count=1, name="Rules")
    assert shown.message is interaction.original_response.return_value and session.active_view is shown
    background.assert_not_called()  # no images to check


async def test_the_buttons_of_a_template_are_restored(session: BuilderSession, background: MagicMock) -> None:
    rows = [[{"kind": "link", "label": "Docs", "url": "https://example.com"}]]
    session.templates = [_template("Rules", button_rows=rows)]
    (select,) = children_of(TemplatesView(session), Select)

    await choose_value(select, "Rules")

    assert [len(row) for row in session.button_rows] == [1]


async def test_a_template_with_embeds_that_could_not_be_rebuilt_warns_about_them(
    session: BuilderSession, background: MagicMock
) -> None:
    session.templates = [_template("Broken", dropped_embeds=2)]
    (select,) = children_of(TemplatesView(session), Select)

    interaction = await choose_value(select, "Broken")

    assert _last_embed(interaction).description == _tr("builder.embed.info.templates.broken_embeds", count=2)
    assert _last_embed(interaction).colour == Colour.orange()


async def test_a_template_that_has_been_deleted_meanwhile_just_shows_the_list_again(session: BuilderSession) -> None:
    session.templates = [_template()]
    (select,) = children_of(TemplatesView(session), Select)
    session.templates = []  # deleted somewhere else
    session.content = "Kept"

    interaction = await choose_value(select, "Rules")

    assert isinstance(shown_view(interaction), TemplatesView) and session.content == "Kept"


async def test_the_images_of_a_loaded_template_are_checked_in_the_background(
    session: BuilderSession, background: MagicMock
) -> None:
    session.templates = [_template("Pics", embeds=[Embed(title="Pics").set_image(url=IMAGE)])]
    (select,) = children_of(TemplatesView(session), Select)

    await choose_value(select, "Pics")

    background.assert_called_once()
    background.call_args_list[-1].args[0].close()  # it is only the check that was started, which these tests run themselves


# ------------------------------------------------------------------ the check of the images in the background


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


def _modal(session: BuilderSession, *, name: str = "Rules", icon: str = "") -> SaveTemplateModal:
    return filled_save_modal(SaveTemplateModal, session, name=name, icon=icon)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    return fake_template_store(monkeypatch, modal_module)


def test_the_modal_starts_empty_for_a_message_that_is_not_from_a_template(session: BuilderSession) -> None:
    modal = SaveTemplateModal(session)

    assert modal.name_input.default is None and modal.icon_input.default is None


def test_the_modal_starts_with_the_template_that_is_loaded(session: BuilderSession) -> None:
    session.templates = [_template("Rules"), EmbedTemplate("Welcome", "👋", "", [])]
    session.active_template_name = "Welcome"

    modal = SaveTemplateModal(session)

    assert modal.name_input.default == "Welcome" and modal.icon_input.default == "👋"


async def test_a_template_is_saved_with_the_text_and_the_filled_embeds_of_the_message(
    session: BuilderSession, stored: SimpleNamespace
) -> None:
    interaction = make_interaction()
    session.content = "Hello"
    session.embeds[:] = [Embed(), Embed(title="Filled")]
    existing = _template("Rules")
    stored.existing = [existing]

    await _modal(session, name="  Rules  ", icon="🔥").on_submit(interaction)

    saved = stored.save.await_args_list[-1].args
    assert saved[0] == session.slashcmd_author_id
    assert (saved[1].name, saved[1].icon, saved[1].content) == ("Rules", "🔥", "Hello")
    assert [embed.title for embed in saved[1].embeds] == ["Filled"]  # the empty one is left out
    assert session.active_template_name == "Rules" and session.templates == [existing]
    assert isinstance(shown_view(interaction), TemplatesView)
    assert _last_embed(interaction).description == _tr("builder.embed.info.templates.saved", count=1, name="Rules")


async def test_without_an_icon_the_default_one_is_used(session: BuilderSession, stored: SimpleNamespace) -> None:
    await _modal(session, icon="  ").on_submit(make_interaction())

    assert stored.save.await_args_list[-1].args[1].icon == DEFAULT_TEMPLATE_ICON


async def test_the_variables_of_the_texts_are_pointed_out_after_saving(
    session: BuilderSession, stored: SimpleNamespace
) -> None:
    session.content = "Hi {user}, {typo}"
    interaction = make_interaction()

    await _modal(session).on_submit(interaction)

    status = _last_embed(interaction)
    assert "`{user}`" in (status.description or "") and "`{typo}`" in (status.description or "")
    assert status.colour == Colour.orange()  # a typo is a warning


async def test_an_icon_that_is_no_emoji_is_refused(session: BuilderSession, stored: SimpleNamespace) -> None:
    interaction = make_interaction()

    await _modal(session, icon="not an emoji").on_submit(interaction)

    assert _last_embed(interaction).description == _tr("builder.errors.invalid_icon")
    stored.save.assert_not_awaited()


async def test_a_new_template_is_refused_when_the_user_has_as_many_as_a_dropdown_holds(
    session: BuilderSession, stored: SimpleNamespace
) -> None:
    stored.existing = [_template(f"T{number}") for number in range(MAX_SELECT_ITEMS)]
    interaction = make_interaction()

    await _modal(session, name="One more").on_submit(interaction)

    assert _last_embed(interaction).description == _tr("builder.errors.template_limit", limit=MAX_SELECT_ITEMS)
    assert session.templates == stored.existing
    stored.save.assert_not_awaited()


async def test_an_existing_template_can_be_overwritten_even_when_the_limit_is_reached(
    session: BuilderSession, stored: SimpleNamespace
) -> None:
    stored.existing = [_template(f"T{number}") for number in range(MAX_SELECT_ITEMS)]

    await _modal(session, name="t3").on_submit(make_interaction())  # the same name, whatever its case

    stored.save.assert_awaited_once()
