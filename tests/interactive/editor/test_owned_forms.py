from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import Button, Select

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.editor.modals import FormLookModal
from features.misc.builder.interactive.models import Action, ActionType, Question, SelectMode
from features.misc.builder.interactive.models import SelectMode as Mode
from tests.interactive.screen_support import AnyView, find_button, only, set_values

LANGUAGE = SupportedLanguage.ENGLISH


def _form(library: InteractiveLibrary, title: str = "Application") -> ItemDraft:
    return library.new_draft(DraftKind.FORM, label=title, questions=[Question("Name?")])


def _opens(form: ItemDraft) -> Action:
    return Action(ActionType.OPEN_FORM, form_id=form.id)


# ------------------------------------------------------------------ the library


def test_a_form_belongs_to_the_button_or_option_that_opens_it() -> None:
    library = InteractiveLibrary()
    button_form, option_form, loose = _form(library, "A"), _form(library, "B"), _form(library, "C")
    button = library.new_draft(DraftKind.BUTTON, label="Apply")
    button.config.actions.append(_opens(button_form))
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    option = select.add_option("Report")
    option.config.actions.append(_opens(option_form))

    assert library.form_owner(button_form.id) == (button, None)
    assert library.form_owner(option_form.id) == (select, option.key)
    assert library.form_owner(loose.id) is None
    assert library.form_owner(4711) is None


def test_forms_nobody_opens_are_forgotten() -> None:
    library = InteractiveLibrary()
    kept, loose = _form(library, "Kept"), _form(library, "Loose")
    button = library.new_draft(DraftKind.BUTTON, label="Apply")
    button.config.actions.append(_opens(kept))

    library.prune_forms()

    assert library.forms() == [kept] and library.get(loose.id) is None


def test_removing_an_element_removes_the_forms_of_its_actions_only() -> None:
    library = InteractiveLibrary()
    first_form, second_form = _form(library, "First"), _form(library, "Second")
    first = library.new_draft(DraftKind.BUTTON, label="One")
    first.config.actions.append(_opens(first_form))
    second = library.new_draft(DraftKind.BUTTON, label="Two")
    second.config.actions.append(_opens(second_form))
    select = library.new_draft(DraftKind.SELECT, mode=Mode.STRINGS)
    third_form = _form(library, "Third")
    select.add_option("Report").config.actions.append(_opens(third_form))

    library.remove(first.id)
    assert library.forms() == [second_form, third_form]

    library.remove(select.id)
    assert library.forms() == [second_form]


# ------------------------------------------------------------------ the screens of both builders


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


@pytest.fixture(params=["embed", "container"])
def screens(request: pytest.FixtureRequest) -> SimpleNamespace:
    """The session and the screens of one builder."""
    module = embed_views if request.param == "embed" else container_views
    session = _embed_session() if request.param == "embed" else _container_session()
    return SimpleNamespace(name=request.param, session=session, views=module)


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _shown(interaction: MagicMock) -> AnyView:
    return interaction.response.edit_message.await_args_list[-1].kwargs["view"]


def _button(view: AnyView, label: str) -> Button:
    return find_button(view, label)


def _buttons(view: AnyView) -> list[str | None]:
    return [child.label for child in view.walk_children() if isinstance(child, Button)]


def _select(view: AnyView, placeholder_part: str) -> Select:
    for child in only(Select, view.walk_children()):
        if placeholder_part in (child.placeholder or ""):
            return child
    raise LookupError(f"no dropdown asks for {placeholder_part!r}")


async def _click(view: AnyView, label: str) -> MagicMock:
    interaction = _interaction()
    await _button(view, label).callback(interaction)
    return interaction


def _button_with_form(screens: SimpleNamespace) -> tuple[ItemDraft, ItemDraft]:
    library = screens.session.library
    form = _form(library)
    button = library.new_draft(DraftKind.BUTTON, label="Apply")
    button.config.actions.append(_opens(form))
    return button, form


async def test_adding_the_open_form_action_creates_a_form_and_shows_it(screens: SimpleNamespace) -> None:
    session = screens.session
    button = session.library.new_draft(DraftKind.BUTTON, label="Apply")
    view = screens.views.ItemActionsView(session, button.id)
    dropdown = _select(view, "Add an action")
    interaction = _interaction()
    set_values(dropdown, ActionType.OPEN_FORM.value)

    await dropdown.callback(interaction)

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, FormLookModal) and session.library.forms() == []
    modal.title_input = SimpleNamespace(value="Application")  # type: ignore[assignment]
    submitted = _interaction()
    await modal.on_submit(submitted)

    (form,) = session.library.forms()
    assert button.config.actions == [_opens(form)] and session.library.form_owner(form.id) == (button, None)
    assert isinstance(_shown(submitted), screens.views.FormView)


async def test_changing_the_open_form_action_shows_its_form(screens: SimpleNamespace) -> None:
    button, form = _button_with_form(screens)
    view = screens.views.ItemActionsView(screens.session, button.id, active_index=0)

    interaction = await _click(view, "Edit")

    assert isinstance(_shown(interaction), screens.views.FormView)
    assert screens.session.library.get(form.id) is form


async def test_deleting_the_open_form_action_deletes_its_form(screens: SimpleNamespace) -> None:
    button, form = _button_with_form(screens)
    view = screens.views.ItemActionsView(screens.session, button.id, active_index=0)

    await _click(view, "Delete")

    assert button.config.actions == [] and screens.session.library.get(form.id) is None


async def test_deleting_an_option_deletes_the_forms_of_its_actions(screens: SimpleNamespace) -> None:
    library = screens.session.library
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    option = select.add_option("Report")
    form = _form(library)
    option.config.actions.append(_opens(form))
    view = screens.views.OptionsView(screens.session, select.id, active_key=option.key)

    await _click(view, "Delete")

    assert select.options == [] and library.get(form.id) is None


def test_the_form_screen_offers_title_questions_actions_and_conditions_but_no_placing(screens: SimpleNamespace) -> None:
    _, form = _button_with_form(screens)

    labels = _buttons(screens.views.FormView(screens.session, form.id))

    assert labels == ["Back", "Title", "Questions", "Actions", "Restrictions"]


async def test_the_form_screen_leads_back_to_the_actions_of_its_button(screens: SimpleNamespace) -> None:
    button, form = _button_with_form(screens)

    interaction = await _click(screens.views.FormView(screens.session, form.id), "Back")

    shown = _shown(interaction)
    assert isinstance(shown, screens.views.ItemActionsView)


async def test_the_form_screen_leads_back_to_the_actions_of_the_option_that_opens_it(screens: SimpleNamespace) -> None:
    library = screens.session.library
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    form = _form(library)
    select.add_option("Report").config.actions.append(_opens(form))

    interaction = await _click(screens.views.FormView(screens.session, form.id), "Back")

    assert isinstance(_shown(interaction), screens.views.ItemActionsView)


async def test_the_screens_of_a_form_lead_back_to_the_form(screens: SimpleNamespace) -> None:
    _, form = _button_with_form(screens)
    views = screens.views

    for view in (
        views.ItemActionsView(screens.session, form.id),
        views.ItemConditionsView(screens.session, form.id),
        views.QuestionsView(screens.session, form.id),
    ):
        interaction = await _click(view, "Back")
        assert isinstance(_shown(interaction), views.FormView)


async def test_the_form_screen_opens_its_sub_screens(screens: SimpleNamespace) -> None:
    _, form = _button_with_form(screens)
    views = screens.views
    expected = {
        "Questions": views.QuestionsView,
        "Actions": views.ItemActionsView,
        "Restrictions": views.ItemConditionsView,
    }

    for label, screen in expected.items():
        interaction = await _click(views.FormView(screens.session, form.id), label)
        assert isinstance(_shown(interaction), screen)

    title = await _click(views.FormView(screens.session, form.id), "Title")
    modal = title.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, FormLookModal) and modal.draft is form


async def test_a_form_cannot_be_added_inside_a_form(screens: SimpleNamespace) -> None:
    _, form = _button_with_form(screens)
    view = screens.views.ItemActionsView(screens.session, form.id)

    dropdown = _select(view, "Add an action")

    assert ActionType.OPEN_FORM.value not in [option.value for option in dropdown.options]
