from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ui import Button, Select

from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.modals import ButtonModal, ConditionModal, FormLookModal, SelectLookModal
from features.misc.builder.interactive.editor.screens import action_editors
from features.misc.builder.interactive.editor.screens import conditions as condition_screen

# noinspection PyProtectedMember
from features.misc.builder.interactive.editor.screens.action_editors import _MessageEditor
from features.misc.builder.interactive.messages import common, screen
from features.misc.builder.interactive.models import Action, ActionType, Condition, ConditionType, MessagePayload
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    children_of,
    choose_value,
    click_button,
    make_interaction,
    shown_view,
    view_text,
)


def _button(screens: SimpleNamespace, label: str = "Gamer") -> ItemDraft:
    return screens.session.library.new_draft(DraftKind.BUTTON, label=label)


def _dropdown(screens: SimpleNamespace) -> ItemDraft:
    draft = screens.session.library.new_draft(DraftKind.SELECT)
    draft.add_option("Red")
    return draft


def _form(screens: SimpleNamespace) -> ItemDraft:
    return screens.session.library.new_draft(DraftKind.FORM, label="Survey")


def _hub(screens: SimpleNamespace, selected: ItemDraft | None = None) -> AnyView:
    screens.session.active_item_id = selected.id if selected is not None else None
    return screens.views.InteractiveHubView(screens.session)


def _selected_item(view: AnyView) -> str | None:
    selects = children_of(view, Select)
    return next((o.value for s in selects for o in s.options if o.default), None)


# ------------------------------------------------------------------ the overview


async def test_when_the_modal_of_a_button_is_done_the_overview_comes_back_with_the_button_selected(
    screens: SimpleNamespace,
) -> None:
    draft = _button(screens)
    interaction = await click_button(_hub(screens, draft), screen(LANGUAGE, "buttons.look"))
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ButtonModal)
    screens.session.active_item_id = None

    done = make_interaction()
    await modal.after(done, draft.id, None)

    assert screens.session.active_item_id == draft.id and type(shown_view(done)) is screens.views.InteractiveHubView


async def test_when_the_modal_of_a_button_refuses_it_the_overview_keeps_what_was_selected(screens: SimpleNamespace) -> None:
    draft = _button(screens)
    interaction = await click_button(_hub(screens, draft), screen(LANGUAGE, "buttons.look"))
    modal = interaction.response.send_modal.await_args_list[-1].args[0]

    done = make_interaction()
    await modal.after(done, None, "Oops")

    assert screens.session.active_item_id == draft.id and "Oops" in view_text(shown_view(done))


async def test_changing_how_a_dropdown_looks_opens_the_modal_for_its_placeholder_and_limits(
    screens: SimpleNamespace,
) -> None:
    interaction = await click_button(_hub(screens, _dropdown(screens)), screen(LANGUAGE, "buttons.look"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], SelectLookModal)


async def test_the_options_of_a_dropdown_are_opened_from_the_overview(screens: SimpleNamespace) -> None:
    interaction = await click_button(_hub(screens, _dropdown(screens)), screen(LANGUAGE, "buttons.options"))

    assert type(shown_view(interaction)) is screens.views.OptionsView


async def test_the_actions_of_a_button_are_opened_from_the_overview(screens: SimpleNamespace) -> None:
    interaction = await click_button(_hub(screens, _button(screens)), screen(LANGUAGE, "buttons.actions"))

    assert type(shown_view(interaction)) is screens.views.ItemActionsView


async def test_the_restrictions_of_an_element_are_opened_from_the_overview(screens: SimpleNamespace) -> None:
    interaction = await click_button(_hub(screens, _button(screens)), screen(LANGUAGE, "buttons.conditions"))

    assert type(shown_view(interaction)) is screens.views.ItemConditionsView


async def test_placing_an_element_opens_the_screen_to_place_it(screens: SimpleNamespace) -> None:
    interaction = await click_button(_hub(screens, _button(screens)), screen(LANGUAGE, "buttons.place"))

    assert type(shown_view(interaction)) is screens.views.PlacementView


async def test_back_from_the_placement_leads_to_the_overview(screens: SimpleNamespace) -> None:
    draft = _button(screens)
    view = screens.views.PlacementView(screens.session, draft.id)
    if screens.name == "embed":  # nothing placed yet: it only asks whether to place the element
        view = shown_view(await click_button(view, common(LANGUAGE, "buttons.yes")))

    interaction = await click_button(view, common(LANGUAGE, "buttons.back"))

    assert type(shown_view(interaction)) is screens.views.InteractiveHubView


async def test_saying_no_to_the_first_placement_leads_to_the_overview(screens: SimpleNamespace) -> None:
    if screens.name == "container":  # a text in the message is a place of its own: without one there is only one place
        screens.session.components.clear()
    draft = _button(screens)

    interaction = await click_button(screens.views.PlacementView(screens.session, draft.id), common(LANGUAGE, "buttons.no"))

    assert type(shown_view(interaction)) is screens.views.InteractiveHubView


# ------------------------------------------------------------------ a form


async def test_back_from_a_form_that_no_action_opens_any_more_leads_to_the_overview(screens: SimpleNamespace) -> None:
    form = _form(screens)

    interaction = await click_button(screens.views.FormView(screens.session, form.id), common(LANGUAGE, "buttons.back"))

    assert type(shown_view(interaction)) is screens.views.InteractiveHubView


async def test_back_from_a_form_leads_to_the_action_that_opens_it(screens: SimpleNamespace) -> None:
    form, button = _form(screens), _button(screens)
    button.config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))

    interaction = await click_button(screens.views.FormView(screens.session, form.id), common(LANGUAGE, "buttons.back"))

    assert type(shown_view(interaction)) is screens.views.ItemActionsView


async def test_the_title_of_a_form_is_changed_in_a_modal_and_the_form_comes_back(screens: SimpleNamespace) -> None:
    form = _form(screens)
    interaction = await click_button(
        screens.views.FormView(screens.session, form.id), screen(LANGUAGE, "buttons.form_title")
    )
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, FormLookModal)

    done = make_interaction()
    await modal.after(done, None, "Oops")

    assert type(shown_view(done)) is screens.views.FormView and "Oops" in view_text(shown_view(done))


async def test_back_from_the_actions_and_the_restrictions_of_a_button_leads_to_the_overview(
    screens: SimpleNamespace,
) -> None:
    button = _button(screens)
    back = common(LANGUAGE, "buttons.back")

    from_actions = await click_button(screens.views.ItemActionsView(screens.session, button.id), back)
    from_conditions = await click_button(screens.views.ItemConditionsView(screens.session, button.id), back)

    assert type(shown_view(from_actions)) is screens.views.InteractiveHubView
    assert type(shown_view(from_conditions)) is screens.views.InteractiveHubView


async def test_back_from_the_actions_of_a_form_and_of_an_option_leads_to_where_they_belong(screens: SimpleNamespace) -> None:
    form, select = _form(screens), _dropdown(screens)
    back = common(LANGUAGE, "buttons.back")

    from_form = await click_button(screens.views.ItemActionsView(screens.session, form.id), back)
    from_option = await click_button(
        screens.views.ItemActionsView(screens.session, select.id, option_key=select.options[0].key), back
    )

    assert type(shown_view(from_form)) is screens.views.FormView
    assert type(shown_view(from_option)) is screens.views.OptionsView


# ------------------------------------------------------------------ the restrictions


def _restricted(screens: SimpleNamespace, *conditions: Condition) -> ItemDraft:
    draft = _button(screens)
    draft.config.conditions.extend(conditions)
    return draft


def _conditions(screens: SimpleNamespace, draft: ItemDraft, **kwargs: object) -> AnyView:
    return screens.views.ItemConditionsView(screens.session, draft.id, **kwargs)


def _buttons(view: AnyView) -> dict[str, Button]:
    return {str(child.label): child for child in view.walk_children() if isinstance(child, Button)}


async def test_changing_a_restriction_opens_the_modal_for_it_and_the_list_comes_back_with_it_selected(
    screens: SimpleNamespace,
) -> None:
    draft = _restricted(
        screens, Condition(ConditionType.ACCOUNT_AGE, amount=5), Condition(ConditionType.COOLDOWN, amount=30)
    )
    view = _conditions(screens, draft, active_index=1)

    interaction = await click_button(view, screen(LANGUAGE, "buttons.edit"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ConditionModal) and modal.index == 1
    done = make_interaction()
    await modal.after(done, "Oops")
    assert "Oops" in view_text(shown_view(done))


async def test_a_restriction_that_needs_nothing_to_be_set_cannot_be_changed(screens: SimpleNamespace) -> None:
    draft = _restricted(screens, Condition(ConditionType.ONCE_PER_USER))

    assert _buttons(_conditions(screens, draft))[screen(LANGUAGE, "buttons.edit")].disabled is True


async def test_a_restriction_is_deleted(screens: SimpleNamespace) -> None:
    draft = _restricted(
        screens, Condition(ConditionType.ACCOUNT_AGE, amount=5), Condition(ConditionType.COOLDOWN, amount=30)
    )

    interaction = await click_button(_conditions(screens, draft, active_index=0), screen(LANGUAGE, "buttons.delete"))

    assert [condition.type for condition in draft.config.conditions] == [ConditionType.COOLDOWN]
    assert type(shown_view(interaction)) is screens.views.ItemConditionsView


async def test_another_restriction_is_chosen_with_the_dropdown(screens: SimpleNamespace) -> None:
    draft = _restricted(
        screens, Condition(ConditionType.ACCOUNT_AGE, amount=5), Condition(ConditionType.COOLDOWN, amount=30)
    )
    switch = children_of(_conditions(screens, draft), Select)[0]

    interaction = await choose_value(switch, "1")

    assert _selected_item(shown_view(interaction)) == "1"


async def test_a_restriction_is_added_with_its_own_modal(screens: SimpleNamespace) -> None:
    draft = _restricted(screens)
    add = children_of(_conditions(screens, draft), Select)[1]

    interaction = await choose_value(add, ConditionType.COOLDOWN.value)

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ConditionModal) and modal.index is None


async def test_an_element_with_all_the_restrictions_it_may_have_takes_no_more(screens: SimpleNamespace) -> None:
    draft = _restricted(
        screens,
        Condition(ConditionType.ACCOUNT_AGE, amount=5),
        Condition(ConditionType.COOLDOWN, amount=30),
        Condition(ConditionType.ONCE_PER_USER),
    )

    add = children_of(_conditions(screens, draft), Select)[1]

    assert add.disabled is True and add.placeholder == screen(LANGUAGE, "placeholders.add_condition_limit")


async def test_a_dropdown_that_has_every_kind_of_restriction_offers_none_to_add(
    screens: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(condition_screen, "MAX_CONDITIONS_PER_ITEM", 99)  # as if the limit were no object
    draft = _restricted(screens, *(Condition(condition_type) for condition_type in ConditionType))

    add = children_of(_conditions(screens, draft), Select)[1]

    assert add.disabled is True and add.placeholder == screen(LANGUAGE, "placeholders.add_condition_full")


# ------------------------------------------------------------------ the actions


def _acting(screens: SimpleNamespace) -> ItemDraft:
    draft = _button(screens)
    draft.config.actions.extend([Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.ROLE_REMOVE, roles=(2,))])
    return draft


async def test_an_action_goes_up_and_the_screen_follows_it(screens: SimpleNamespace) -> None:
    draft = _acting(screens)
    first, second = draft.config.actions

    interaction = await click_button(
        screens.views.ItemActionsView(screens.session, draft.id, active_index=1), common(LANGUAGE, "buttons.up")
    )

    assert draft.config.actions == [second, first] and _selected_item(shown_view(interaction)) == "0"


async def test_another_action_is_chosen_with_the_dropdown(screens: SimpleNamespace) -> None:
    draft = _acting(screens)
    switch = children_of(screens.views.ItemActionsView(screens.session, draft.id), Select)[0]

    interaction = await choose_value(switch, "1")

    assert _selected_item(shown_view(interaction)) == "1"


# ------------------------------------------------------------------ the message of an action


@pytest.fixture
def editor(screens: SimpleNamespace) -> _MessageEditor:
    draft = _button(screens)
    draft.config.actions.append(Action(ActionType.REPLY, payload=MessagePayload("Hi")))
    view = screens.views.MessageActionView(screens.session, draft.id, index=0)
    return _MessageEditor(view.host, draft.id, None, 0, None)


async def test_a_message_that_the_modal_refused_is_shown_with_the_reason(
    screens: SimpleNamespace, editor: _MessageEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(
        action_editors, "load_template_choices", AsyncMock(return_value=SimpleNamespace(embed=[], container=[]))
    )
    interaction = make_interaction()
    await editor.on_content(interaction)
    modal = interaction.response.send_modal.await_args_list[-1].args[0]

    done = make_interaction()
    await modal.after(done, None, "Oops")

    assert type(shown_view(done)) is screens.views.MessageActionView and "Oops" in view_text(shown_view(done))


async def test_a_message_without_a_template_has_nothing_to_preview(screens: SimpleNamespace, editor: _MessageEditor) -> None:
    interaction = make_interaction()

    await editor.on_preview(interaction)  # a plain text is not a template

    assert type(shown_view(interaction)) is screens.views.MessageActionView
