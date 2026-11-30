from types import SimpleNamespace

from discord.ui import Button, Select

from core.discord_api.limits import MAX_SELECT_ITEMS
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.modals import OptionModal, QuestionModal, RoleOptionsModal
from features.misc.builder.interactive.messages import common, screen
from features.misc.builder.interactive.models import MAX_QUESTIONS_PER_FORM, Question, SelectMode
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    children_of,
    choose_value,
    click_button,
    find_button,
    shown_view,
)


def _labels(view: AnyView) -> list[str]:
    return [str(child.label) for child in view.walk_children() if isinstance(child, Button)]


def _button(view: AnyView, label: str) -> Button:
    return find_button(view, label)


def _selected(view: AnyView) -> str | None:
    (select,) = children_of(view, Select)
    return next((option.value for option in select.options if option.default), None)


# ------------------------------------------------------------------ the options of a dropdown


def _dropdown(screens: SimpleNamespace, options: int = 3, mode: SelectMode = SelectMode.STRINGS) -> ItemDraft:
    draft = screens.session.library.new_draft(DraftKind.SELECT, mode=mode)
    for number in range(options):
        if mode is SelectMode.ROLES:
            draft.add_option(f"Role {number}", role_id=100 + number)
        else:
            draft.add_option(f"Option {number}")
    return draft


def _options(screens: SimpleNamespace, draft: ItemDraft, **kwargs: object) -> AnyView:
    return screens.views.OptionsView(screens.session, draft.id, **kwargs)


def test_the_first_option_is_selected_unless_another_is_asked_for(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)

    assert _selected(_options(screens, draft)) == draft.options[0].key
    assert _selected(_options(screens, draft, active_key=draft.options[2].key)) == draft.options[2].key
    assert _selected(_options(screens, draft, active_key="gone")) == draft.options[0].key


def test_without_options_there_is_nothing_to_choose_and_only_going_back_and_adding_are_offered(
    screens: SimpleNamespace,
) -> None:
    view = _options(screens, _dropdown(screens, 0))
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == screen(LANGUAGE, "placeholders.no_options")
    assert _labels(view) == [common(LANGUAGE, "buttons.back"), screen(LANGUAGE, "buttons.option_add")]


def test_a_dropdown_with_all_the_options_it_may_have_takes_no_more(screens: SimpleNamespace) -> None:
    view = _options(screens, _dropdown(screens, MAX_SELECT_ITEMS))

    assert screen(LANGUAGE, "buttons.option_add") not in _labels(view)


def test_the_first_option_cannot_go_up_and_the_last_cannot_go_down(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    up, down = common(LANGUAGE, "buttons.up"), common(LANGUAGE, "buttons.down")

    first = _labels(_options(screens, draft, active_key=draft.options[0].key))
    middle = _labels(_options(screens, draft, active_key=draft.options[1].key))
    last = _labels(_options(screens, draft, active_key=draft.options[2].key))

    assert (up in first, down in first) == (False, True)
    assert (up in middle, down in middle) == (True, True)
    assert (up in last, down in last) == (True, False)


def test_the_options_of_a_role_dropdown_have_no_actions_or_restrictions(screens: SimpleNamespace) -> None:
    labels = _labels(_options(screens, _dropdown(screens, mode=SelectMode.ROLES)))

    assert screen(LANGUAGE, "buttons.actions") not in labels and screen(LANGUAGE, "buttons.conditions") not in labels
    assert screen(LANGUAGE, "buttons.look") in labels


def test_an_error_is_shown_on_the_screen(screens: SimpleNamespace) -> None:
    from tests.interactive.screen_support import view_text

    assert "Oops" in view_text(_options(screens, _dropdown(screens), error="Oops"))


async def test_back_leads_to_the_overview(screens: SimpleNamespace) -> None:
    interaction = await click_button(_options(screens, _dropdown(screens)), common(LANGUAGE, "buttons.back"))

    assert type(shown_view(interaction)) is screens.views.InteractiveHubView


async def test_adding_opens_the_modal_for_a_new_option(screens: SimpleNamespace) -> None:
    interaction = await click_button(_options(screens, _dropdown(screens)), screen(LANGUAGE, "buttons.option_add"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, OptionModal) and modal.option is None


async def test_adding_to_a_role_dropdown_opens_the_modal_to_pick_roles(screens: SimpleNamespace) -> None:
    view = _options(screens, _dropdown(screens, mode=SelectMode.ROLES))

    interaction = await click_button(view, screen(LANGUAGE, "buttons.option_add"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], RoleOptionsModal)


async def test_changing_how_an_option_looks_opens_the_modal_for_it(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    view = _options(screens, draft, active_key=draft.options[1].key)

    interaction = await click_button(view, screen(LANGUAGE, "buttons.look"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, OptionModal) and modal.option is draft.options[1]


async def test_when_a_modal_is_done_the_list_comes_back_with_what_was_changed_selected(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    view = _options(screens, draft)
    interaction = await click_button(view, screen(LANGUAGE, "buttons.option_add"))
    modal = interaction.response.send_modal.await_args_list[-1].args[0]

    done = await _after(modal, draft.options[2].key, "Oops")

    assert _selected(shown_view(done)) == draft.options[2].key


async def test_a_modal_that_names_no_option_keeps_the_one_that_was_selected(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    view = _options(screens, draft, active_key=draft.options[1].key)
    interaction = await click_button(view, screen(LANGUAGE, "buttons.option_add"))
    modal = interaction.response.send_modal.await_args_list[-1].args[0]

    done = await _after(modal, None, None)

    assert _selected(shown_view(done)) == draft.options[1].key


async def _after(modal: object, key: str | int | None, problem: str | None):  # type: ignore[no-untyped-def]
    from tests.interactive.screen_support import make_interaction

    interaction = make_interaction()
    await modal.after(interaction, key, problem)  # type: ignore[attr-defined]
    return interaction


async def test_deleting_an_option_removes_it(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    gone = draft.options[1]
    view = _options(screens, draft, active_key=gone.key)

    interaction = await click_button(view, screen(LANGUAGE, "buttons.delete"))

    assert gone not in draft.options and len(draft.options) == 2
    assert type(shown_view(interaction)) is screens.views.OptionsView


async def test_the_actions_and_the_restrictions_of_an_option_open_their_own_screens(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    view = _options(screens, draft, active_key=draft.options[1].key)

    actions = await click_button(view, screen(LANGUAGE, "buttons.actions"))
    conditions = await click_button(view, screen(LANGUAGE, "buttons.conditions"))

    assert type(shown_view(actions)) is screens.views.ItemActionsView
    assert type(shown_view(conditions)) is screens.views.ItemConditionsView


async def test_an_option_goes_up_and_down_and_stays_selected(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    first, second, third = draft.options
    view = _options(screens, draft, active_key=second.key)

    interaction = await click_button(view, common(LANGUAGE, "buttons.up"))
    assert draft.options == [second, first, third] and _selected(shown_view(interaction)) == second.key

    interaction = await click_button(_options(screens, draft, active_key=second.key), common(LANGUAGE, "buttons.down"))
    assert draft.options == [first, second, third] and _selected(shown_view(interaction)) == second.key


async def test_another_option_is_chosen_with_the_dropdown(screens: SimpleNamespace) -> None:
    draft = _dropdown(screens)
    (select,) = children_of(_options(screens, draft), Select)

    interaction = await choose_value(select, draft.options[2].key)

    assert _selected(shown_view(interaction)) == draft.options[2].key


async def test_choosing_in_a_dropdown_without_options_changes_nothing(screens: SimpleNamespace) -> None:
    (select,) = children_of(_options(screens, _dropdown(screens, 0)), Select)

    interaction = await choose_value(select, "__none__")

    interaction.response.edit_message.assert_not_awaited()


# ------------------------------------------------------------------ the questions of a form


def _form(screens: SimpleNamespace, questions: int = 3) -> ItemDraft:
    draft = screens.session.library.new_draft(DraftKind.FORM, label="Survey")
    draft.questions.extend(Question(f"Question {number}") for number in range(questions))
    return draft


def _questions(screens: SimpleNamespace, draft: ItemDraft, **kwargs: object) -> AnyView:
    return screens.views.QuestionsView(screens.session, draft.id, **kwargs)


def _selected_index(view: AnyView) -> int | None:
    value = _selected(view)
    return int(value) if value is not None else None


def test_the_first_question_is_selected_unless_another_is_asked_for(screens: SimpleNamespace) -> None:
    form = _form(screens)

    assert _selected_index(_questions(screens, form)) == 0
    assert _selected_index(_questions(screens, form, active_index=2)) == 2
    assert _selected_index(_questions(screens, form, active_index=9)) == 2  # kept within the list


def test_without_questions_there_is_nothing_to_choose_change_or_delete(screens: SimpleNamespace) -> None:
    view = _questions(screens, _form(screens, 0))
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == screen(LANGUAGE, "placeholders.no_questions")
    for label in (screen(LANGUAGE, "buttons.edit"), screen(LANGUAGE, "buttons.delete")):
        assert _button(view, label).disabled is True


def test_a_form_with_all_the_questions_it_may_have_takes_no_more(screens: SimpleNamespace) -> None:
    view = _questions(screens, _form(screens, MAX_QUESTIONS_PER_FORM))

    assert _button(view, screen(LANGUAGE, "buttons.question_add")).disabled is True


def test_the_first_question_cannot_go_up_and_the_last_cannot_go_down(screens: SimpleNamespace) -> None:
    form = _form(screens)
    up, down = common(LANGUAGE, "buttons.up"), common(LANGUAGE, "buttons.down")

    first = _questions(screens, form, active_index=0)
    last = _questions(screens, form, active_index=2)

    assert (_button(first, up).disabled, _button(first, down).disabled) == (True, False)
    assert (_button(last, up).disabled, _button(last, down).disabled) == (False, True)


async def test_back_leads_to_the_form(screens: SimpleNamespace) -> None:
    interaction = await click_button(_questions(screens, _form(screens)), common(LANGUAGE, "buttons.back"))

    assert type(shown_view(interaction)) is screens.views.FormView


async def test_adding_opens_the_modal_for_a_new_question(screens: SimpleNamespace) -> None:
    interaction = await click_button(_questions(screens, _form(screens)), screen(LANGUAGE, "buttons.question_add"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, QuestionModal) and modal.index is None


async def test_changing_a_question_opens_the_modal_for_it(screens: SimpleNamespace) -> None:
    view = _questions(screens, _form(screens), active_index=1)

    interaction = await click_button(view, screen(LANGUAGE, "buttons.edit"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, QuestionModal) and modal.index == 1


async def test_when_the_modal_is_done_the_list_comes_back_with_the_question_selected(screens: SimpleNamespace) -> None:
    view = _questions(screens, _form(screens))
    interaction = await click_button(view, screen(LANGUAGE, "buttons.question_add"))
    modal = interaction.response.send_modal.await_args_list[-1].args[0]

    done = await _after(modal, 2, "Oops")

    assert _selected_index(shown_view(done)) == 2


async def test_deleting_a_question_removes_it_and_selects_the_one_that_takes_its_place(screens: SimpleNamespace) -> None:
    form = _form(screens)
    view = _questions(screens, form, active_index=1)

    interaction = await click_button(view, screen(LANGUAGE, "buttons.delete"))

    assert [question.label for question in form.questions] == ["Question 0", "Question 2"]
    assert _selected_index(shown_view(interaction)) == 1


async def test_a_question_goes_up_and_down_and_stays_selected(screens: SimpleNamespace) -> None:
    form = _form(screens)

    interaction = await click_button(_questions(screens, form, active_index=1), common(LANGUAGE, "buttons.up"))
    assert [q.label for q in form.questions] == ["Question 1", "Question 0", "Question 2"]
    assert _selected_index(shown_view(interaction)) == 0

    interaction = await click_button(_questions(screens, form, active_index=0), common(LANGUAGE, "buttons.down"))
    assert [q.label for q in form.questions] == ["Question 0", "Question 1", "Question 2"]
    assert _selected_index(shown_view(interaction)) == 1


async def test_another_question_is_chosen_with_the_dropdown(screens: SimpleNamespace) -> None:
    (select,) = children_of(_questions(screens, _form(screens)), Select)

    interaction = await choose_value(select, "2")

    assert _selected_index(shown_view(interaction)) == 2
