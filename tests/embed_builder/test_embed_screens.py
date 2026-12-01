from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord import Colour, Embed
from discord.ui import Button, ChannelSelect, Select

from core.discord_api.limits import MAX_EMBED_COUNT, MAX_EMBED_FIELDS
from core.i18n.translator import translate
from features.misc.builder.embed.modals import (
    ChannelModal,
    EmbedAuthorModal,
    EmbedColourModal,
    EmbedFieldModal,
    EmbedFooterModal,
    EmbedImagesModal,
    EmbedTimestampModal,
    EmbedTitleDescModal,
    MessageContentModal,
)
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item
from features.misc.builder.embed.util.templates import EmbedTemplate
from features.misc.builder.embed.views import base, gui
from features.misc.builder.embed.views.base import (
    BuilderScreenView,
    create_embed_label,
    create_success_embed,
    has_message_content,
    show,
    track_active_view,
)
from features.misc.builder.embed.views.embed_list import EmbedListView
from features.misc.builder.embed.views.fields import EmbedFieldsView
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.interactive import InteractiveHubView
from features.misc.builder.embed.views.send import SendConfirmView
from features.misc.builder.embed.views.templates import TemplatesView
from features.misc.builder.embed.views.webhook import WebhookView
from features.misc.builder.interactive.draft import DraftKind
from tests.embed_builder.conftest import session_with_channel
from tests.interactive.screen_support import LANGUAGE, children_of, choose_value, click_button, make_interaction, shown_view
from tests.shared_support import (
    erroring_into_the_handler,
    expiring_after_the_message_is_gone,
    expiring_with_a_message,
    expiring_without_a_message,
)


def _tr(key: str, **kwargs: Any) -> str:
    return translate(LANGUAGE, key, **kwargs)


def _buttons(view: object) -> dict[str, Button]:
    return {str(b.label): b for b in view.walk_children() if isinstance(b, Button)}  # type: ignore[attr-defined]


class _Screen(BuilderScreenView):
    """A screen of the builder with nothing on it."""

    def __init__(self, session: BuilderSession) -> None:
        super().__init__()
        self.session = session


def _several(session: BuilderSession, count: int) -> list[Embed]:
    session.embeds[:] = [Embed(title=f"Embed {number}") for number in range(count)]
    return session.embeds


# ------------------------------------------------------------------ what every screen shares


async def test_a_screen_that_was_never_sent_has_nothing_to_disable(session: BuilderSession) -> None:
    await expiring_without_a_message(_Screen(session))


async def test_the_controls_of_a_sent_screen_are_disabled_when_it_expires(session: BuilderSession) -> None:
    view = _Screen(session)
    controls: list[Any] = [Button(label="Go"), Select(options=[]), ChannelSelect()]
    for control in controls:
        view.add_item(control)

    await expiring_with_a_message(view, controls)


async def test_a_message_that_is_gone_does_not_make_the_timeout_fail(session: BuilderSession) -> None:
    await expiring_after_the_message_is_gone(_Screen(session))


async def test_an_unhandled_error_goes_to_the_error_handler(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await erroring_into_the_handler(_Screen(session), monkeypatch, base)


async def test_showing_a_screen_replaces_the_one_on_display_and_stops_it(session: BuilderSession) -> None:
    old, new = _Screen(session), _Screen(session)
    new.content, new.embeds = "Text", [Embed(title="T")]
    session.active_view = old
    interaction = make_interaction()

    await show(interaction, new)

    assert session.active_view is new and old.is_finished()
    interaction.response.edit_message.assert_awaited_once_with(content="Text", embeds=new.embeds, view=new)
    assert new.message is interaction.original_response.return_value


def test_showing_the_same_screen_again_does_not_stop_it(session: BuilderSession) -> None:
    view = _Screen(session)
    session.active_view = view

    track_active_view(view)

    assert not view.is_finished() and session.active_view is view


def test_an_embed_is_named_by_its_number_and_what_it_says(session: BuilderSession) -> None:
    assert create_embed_label(session, Embed(title="Hello"), 2) == _tr(
        "builder.embed.placeholders.embed_option_snippet", number=2, snippet="Hello"
    )
    assert create_embed_label(session, Embed(), 3) == _tr(
        "builder.embed.placeholders.embed_option_label_empty", number=3, snippet=""
    )


async def test_a_message_with_a_text_or_a_filled_embed_can_be_sent(session: BuilderSession) -> None:
    view, interaction = _Screen(session), make_interaction()
    session.content = "Hello"
    assert await has_message_content(interaction, session, view) is True

    session.content, session.embeds[:] = "", [Embed(title="Filled")]
    assert await has_message_content(interaction, session, view) is True
    interaction.response.edit_message.assert_not_awaited()


async def test_a_message_with_nothing_in_it_is_refused_with_an_error_below_the_screen(session: BuilderSession) -> None:
    view, interaction = _Screen(session), make_interaction()
    view.embeds = [Embed(title="Screen")]

    assert await has_message_content(interaction, session, view) is False

    embeds = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert embeds[0].title == "Screen" and embeds[1].description == _tr("builder.embed.errors.nothing_to_send")


def test_a_success_is_green_and_can_link_to_the_message(session: BuilderSession) -> None:
    plain = create_success_embed(session, "builder.embed.errors.nothing_to_send")
    linked = create_success_embed(session, "builder.embed.errors.nothing_to_send", "https://discord.com/x")

    assert plain.colour == Colour.green() and plain.description == _tr("builder.embed.errors.nothing_to_send")
    assert (linked.description or "").startswith(plain.description or "") and "https://discord.com/x" in (
        linked.description or ""
    )


# ------------------------------------------------------------------ the main screen


def test_a_new_message_offers_to_send_to_set_a_sender_to_choose_a_channel_and_to_open_the_templates(
    session: BuilderSession,
) -> None:
    buttons = _buttons(EmbedBuilderGUI(session))

    assert set(buttons) == {
        _tr("builder.buttons.send"),
        _tr("builder.buttons.webhook"),
        _tr("builder.buttons.channel"),
        _tr("builder.buttons.templates"),
    }
    assert buttons[_tr("builder.buttons.webhook")].disabled is False


def test_a_person_who_may_not_manage_webhooks_cannot_set_a_sender() -> None:
    buttons = _buttons(EmbedBuilderGUI(session_with_channel(manage_webhooks=False)))

    assert buttons[_tr("builder.buttons.webhook")].disabled is True


def test_the_button_for_the_channel_names_the_channel_that_was_chosen(session: BuilderSession) -> None:
    session.channel = SimpleNamespace(  # type: ignore[assignment]
        name="announcements", permissions_for=lambda member: SimpleNamespace(manage_webhooks=True)
    )

    assert "#announcements" in _buttons(EmbedBuilderGUI(session))


def test_a_message_that_is_edited_in_place_is_saved_not_sent(session: BuilderSession) -> None:
    session.edit_mode = True

    assert set(_buttons(EmbedBuilderGUI(session))) == {_tr("builder.buttons.edit_save"), _tr("builder.buttons.templates")}


def test_the_preview_shows_what_is_filled_in_and_leaves_out_the_empty_embeds(session: BuilderSession) -> None:
    session.content = "Hello"
    session.embeds[:] = [Embed(), Embed(title="Filled")]

    view = EmbedBuilderGUI(session)

    assert view.content == "Hello" and [embed.title for embed in view.embeds] == ["Filled"]


def test_the_dropdown_offers_every_editor(session: BuilderSession) -> None:
    (select,) = children_of(EmbedBuilderGUI(session), Select)

    assert [option.value for option in select.options] == [
        "embed_list",
        "embed_buttons",
        "embed_content",
        "embed_colors",
        "embed_title",
        "embed_images",
        "embed_author",
        "embed_fields",
        "embed_footer",
        "embed_timestamp",
    ]
    assert select.placeholder == _tr("builder.select.placeholder")


def test_with_one_embed_there_is_no_order_to_change(session: BuilderSession) -> None:
    labels = set(_buttons(EmbedBuilderGUI(session)))

    assert _tr("builder.buttons.up") not in labels and _tr("builder.buttons.down") not in labels


def test_with_several_embeds_the_active_one_is_named_and_can_be_moved(session: BuilderSession) -> None:
    _several(session, 3)
    up, down = _tr("builder.buttons.up"), _tr("builder.buttons.down")

    first = _buttons(EmbedBuilderGUI(session))
    session.active_embed_index = 2
    last = _buttons(EmbedBuilderGUI(session))

    assert (first[up].disabled, first[down].disabled) == (True, False)
    assert (last[up].disabled, last[down].disabled) == (False, True)
    assert create_embed_label(session, session.active_embed, 3) in last


def test_the_buttons_and_dropdowns_the_message_has_are_counted_below_the_dropdown(session: BuilderSession) -> None:
    draft = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    assert place_item(session, draft, "new_row") is None

    owned = [b for b in _buttons(EmbedBuilderGUI(session)).values() if b.custom_id == "embed:gui:owned"]

    assert len(owned) == 1 and owned[0].disabled is True


@pytest.mark.parametrize(
    ("value", "modal"),
    [
        ("embed_content", MessageContentModal),
        ("embed_colors", EmbedColourModal),
        ("embed_title", EmbedTitleDescModal),
        ("embed_images", EmbedImagesModal),
        ("embed_author", EmbedAuthorModal),
        ("embed_footer", EmbedFooterModal),
        ("embed_timestamp", EmbedTimestampModal),
    ],
)
async def test_most_editors_open_as_a_modal(session: BuilderSession, value: str, modal: type) -> None:
    (select,) = children_of(EmbedBuilderGUI(session), Select)

    interaction = await choose_value(select, value)

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], modal)


@pytest.mark.parametrize(
    ("value", "screen"),
    [("embed_list", EmbedListView), ("embed_buttons", InteractiveHubView), ("embed_fields", EmbedFieldsView)],
)
async def test_the_other_editors_open_as_a_screen(session: BuilderSession, value: str, screen: type) -> None:
    session.active_item_id = 4
    (select,) = children_of(EmbedBuilderGUI(session), Select)

    interaction = await choose_value(select, value)

    assert isinstance(shown_view(interaction), screen)
    if value == "embed_buttons":
        assert session.active_item_id is None  # the screen opens on its overview


async def test_an_editor_for_an_embed_creates_one_when_there_is_none(session: BuilderSession) -> None:
    session.embeds.clear()
    (select,) = children_of(EmbedBuilderGUI(session), Select)

    await choose_value(select, "embed_title")

    assert len(session.embeds) == 1 and session.active_embed_index == 0


async def test_the_text_of_the_message_needs_no_embed(session: BuilderSession) -> None:
    session.embeds.clear()
    (select,) = children_of(EmbedBuilderGUI(session), Select)

    await choose_value(select, "embed_content")

    assert session.embeds == []


async def test_the_send_button_asks_for_confirmation(session: BuilderSession) -> None:
    interaction = await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.send"))

    assert isinstance(shown_view(interaction), SendConfirmView)


async def test_the_save_button_hands_over_to_the_saving_of_the_message(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.edit_mode = True
    save = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(gui, "save_message_changes", save)
    view = EmbedBuilderGUI(session)

    interaction = await click_button(view, _tr("builder.buttons.edit_save"))

    save.assert_awaited_once_with(interaction, session, view)


async def test_the_webhook_button_opens_the_webhook_screen(session: BuilderSession) -> None:
    interaction = await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.webhook"))

    assert isinstance(shown_view(interaction), WebhookView)


async def test_the_channel_button_opens_the_modal(session: BuilderSession) -> None:
    interaction = await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.channel"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], ChannelModal)


async def test_the_templates_button_loads_the_templates_of_the_user_and_opens_their_screen(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = EmbedTemplate("Rules", "📜", "", [])
    loaded = AsyncMock(return_value=[template])
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(gui, "load_user_templates", loaded)

    interaction = await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.templates"))

    loaded.assert_awaited_once_with(session.slashcmd_author_id)
    assert session.templates == [template] and isinstance(shown_view(interaction), TemplatesView)


async def test_the_active_embed_is_moved_up_and_down_from_the_main_screen(session: BuilderSession) -> None:
    first, second, third = _several(session, 3)
    session.active_embed_index = 1

    interaction = await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.up"))
    assert session.embeds == [second, first, third] and isinstance(shown_view(interaction), EmbedBuilderGUI)

    await click_button(EmbedBuilderGUI(session), _tr("builder.buttons.down"))
    assert session.embeds == [first, second, third] and session.active_embed_index == 1


# ------------------------------------------------------------------ the list of embeds


def _embed_select(view: EmbedListView) -> Select:
    (select,) = children_of(view, Select)
    return select


def test_the_embeds_are_listed_and_the_active_one_is_selected(session: BuilderSession) -> None:
    _several(session, 3)
    session.active_embed_index = 1
    view = EmbedListView(session)
    select = _embed_select(view)

    assert [(option.value, option.default) for option in select.options] == [("0", False), ("1", True), ("2", False)]
    assert select.disabled is False and select.placeholder == _tr("builder.embed.placeholders.embed_list_select")
    assert view.embeds == [view.info_embed]


def test_the_first_embed_cannot_go_up_and_the_last_cannot_go_down(session: BuilderSession) -> None:
    _several(session, 3)
    up, down = _tr("builder.buttons.up"), _tr("builder.buttons.down")

    first = _buttons(EmbedListView(session))
    session.active_embed_index = 2
    last = _buttons(EmbedListView(session))

    assert (first[up].disabled, first[down].disabled) == (True, False)
    assert (last[up].disabled, last[down].disabled) == (False, True)


def test_without_embeds_there_is_nothing_to_choose_remove_or_order(session: BuilderSession) -> None:
    session.embeds.clear()
    view = EmbedListView(session)
    select = _embed_select(view)

    assert select.disabled is True and select.placeholder == _tr("builder.embed.placeholders.embed_list_empty")
    labels = _buttons(view)
    assert labels[_tr("builder.embed.buttons.embed_remove")].disabled is True
    assert _tr("builder.buttons.up") not in labels and _tr("builder.buttons.down") not in labels


def test_a_message_that_has_all_the_embeds_it_may_have_takes_no_more(session: BuilderSession) -> None:
    _several(session, MAX_EMBED_COUNT)

    assert _buttons(EmbedListView(session))[_tr("builder.embed.buttons.embed_add")].disabled is True


async def test_back_leads_to_the_main_screen(session: BuilderSession) -> None:
    interaction = await click_button(EmbedListView(session), _tr("builder.buttons.back"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_a_new_embed_gets_a_title_to_be_seen_and_becomes_the_active_one(session: BuilderSession) -> None:
    interaction = await click_button(EmbedListView(session), _tr("builder.embed.buttons.embed_add"))

    assert len(session.embeds) == 2 and session.active_embed_index == 1
    assert session.active_embed.title == _tr("builder.embed.placeholders.embed_placeholder_title")
    assert isinstance(shown_view(interaction), EmbedListView)


async def test_a_message_that_is_full_takes_no_new_embed(session: BuilderSession) -> None:
    _several(session, MAX_EMBED_COUNT)

    interaction = await click_button(EmbedListView(session), _tr("builder.embed.buttons.embed_add"))

    error = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1]
    assert error.description == _tr("builder.embed.errors.embed_limit", limit=MAX_EMBED_COUNT)
    assert len(session.embeds) == MAX_EMBED_COUNT


async def test_the_active_embed_is_removed_and_the_one_before_it_becomes_active(session: BuilderSession) -> None:
    first, second = _several(session, 2)
    session.active_embed_index = 1

    interaction = await click_button(EmbedListView(session), _tr("builder.embed.buttons.embed_remove"))

    assert session.embeds == [first] and session.active_embed_index == 0 and second not in session.embeds
    assert isinstance(shown_view(interaction), EmbedListView)


async def test_removing_without_embeds_changes_nothing(session: BuilderSession) -> None:
    session.embeds.clear()

    interaction = await click_button(EmbedListView(session), _tr("builder.embed.buttons.embed_remove"))

    assert session.embeds == [] and isinstance(shown_view(interaction), EmbedListView)


async def test_another_embed_is_chosen_with_the_dropdown(session: BuilderSession) -> None:
    _several(session, 3)

    interaction = await choose_value(_embed_select(EmbedListView(session)), "2")

    assert session.active_embed_index == 2 and isinstance(shown_view(interaction), EmbedListView)


async def test_the_active_embed_is_moved_up_and_down_in_the_list(session: BuilderSession) -> None:
    first, second, third = _several(session, 3)
    session.active_embed_index = 1

    await click_button(EmbedListView(session), _tr("builder.buttons.up"))
    assert session.embeds == [second, first, third]

    await click_button(EmbedListView(session), _tr("builder.buttons.down"))
    assert session.embeds == [first, second, third]


# ------------------------------------------------------------------ the fields of an embed


def _fielded(session: BuilderSession, count: int) -> Embed:
    embed = session.active_embed
    for number in range(count):
        embed.add_field(name=f"Field {number}", value="value")
    return embed


def _field_select(view: EmbedFieldsView) -> Select:
    (select,) = children_of(view, Select)
    return select


def test_an_embed_without_fields_has_nothing_to_choose_edit_or_order(session: BuilderSession) -> None:
    view = EmbedFieldsView(session)
    buttons = _buttons(view)

    assert session.active_field is None
    assert _field_select(view).disabled is True
    assert _field_select(view).placeholder == _tr("builder.embed.placeholders.fields_empty")
    for key in (
        "builder.embed.buttons.field_edit",
        "builder.embed.buttons.field_delete",
        "builder.buttons.up",
        "builder.buttons.down",
    ):
        assert buttons[_tr(key)].disabled is True


def test_the_first_field_is_selected_and_the_ends_cannot_go_further(session: BuilderSession) -> None:
    _fielded(session, 3)
    up, down = _tr("builder.buttons.up"), _tr("builder.buttons.down")

    first = _buttons(EmbedFieldsView(session))
    session.active_field = 2
    last = _buttons(EmbedFieldsView(session))

    assert (first[up].disabled, first[down].disabled) == (True, False)
    assert (last[up].disabled, last[down].disabled) == (False, True)


def test_a_field_without_a_name_is_listed_by_a_placeholder(session: BuilderSession) -> None:
    session.active_embed.add_field(name="", value="value")
    session.active_embed.add_field(name="x" * 256, value="value")

    select = _field_select(EmbedFieldsView(session))

    assert select.options[0].label == _tr("builder.embed.placeholders.field_option_empty_name")
    assert len(select.options[1].label) == 100


def test_the_selected_field_stays_in_range(session: BuilderSession) -> None:
    _fielded(session, 2)
    session.active_field = 7
    EmbedFieldsView(session)
    assert session.active_field == 1

    session.active_embed.clear_fields()
    session.active_field = 3
    EmbedFieldsView(session)
    assert session.active_field is None


def test_an_embed_that_has_all_the_fields_it_may_have_takes_no_more(session: BuilderSession) -> None:
    _fielded(session, MAX_EMBED_FIELDS)

    assert _buttons(EmbedFieldsView(session))[_tr("builder.embed.buttons.field_add")].disabled is True


async def test_back_leads_from_the_fields_to_the_main_screen(session: BuilderSession) -> None:
    interaction = await click_button(EmbedFieldsView(session), _tr("builder.buttons.back"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_adding_a_field_opens_the_modal(session: BuilderSession) -> None:
    interaction = await click_button(EmbedFieldsView(session), _tr("builder.embed.buttons.field_add"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, EmbedFieldModal) and modal.field_index is None


async def test_an_embed_that_is_full_takes_no_new_field(session: BuilderSession) -> None:
    _fielded(session, MAX_EMBED_FIELDS)

    interaction = await click_button(EmbedFieldsView(session), _tr("builder.embed.buttons.field_add"))

    error = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1]
    assert error.description == _tr("builder.embed.errors.field_limit", limit=MAX_EMBED_FIELDS)
    interaction.response.send_modal.assert_not_awaited()


async def test_editing_a_field_opens_the_modal_for_it(session: BuilderSession) -> None:
    _fielded(session, 3)
    session.active_field = 1

    interaction = await click_button(EmbedFieldsView(session), _tr("builder.embed.buttons.field_edit"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, EmbedFieldModal) and modal.field_index == 1


async def test_deleting_a_field_selects_the_one_that_takes_its_place(session: BuilderSession) -> None:
    embed = _fielded(session, 3)
    session.active_field = 2

    interaction = await click_button(EmbedFieldsView(session), _tr("builder.embed.buttons.field_delete"))

    assert [f.name for f in embed.fields] == ["Field 0", "Field 1"] and session.active_field == 1
    assert isinstance(shown_view(interaction), EmbedFieldsView)


async def test_deleting_the_last_field_leaves_nothing_selected(session: BuilderSession) -> None:
    _fielded(session, 1)

    await click_button(EmbedFieldsView(session), _tr("builder.embed.buttons.field_delete"))

    assert session.active_field is None


async def test_another_field_is_chosen_with_the_dropdown(session: BuilderSession) -> None:
    _fielded(session, 3)

    interaction = await choose_value(_field_select(EmbedFieldsView(session)), "2")

    assert session.active_field == 2 and isinstance(shown_view(interaction), EmbedFieldsView)


async def test_a_field_goes_up_and_down_and_stays_selected(session: BuilderSession) -> None:
    embed = _fielded(session, 3)
    session.active_field = 1

    await click_button(EmbedFieldsView(session), _tr("builder.buttons.up"))
    assert [f.name for f in embed.fields] == ["Field 1", "Field 0", "Field 2"] and session.active_field == 0

    await click_button(EmbedFieldsView(session), _tr("builder.buttons.down"))
    assert [f.name for f in embed.fields] == ["Field 0", "Field 1", "Field 2"] and session.active_field == 1
