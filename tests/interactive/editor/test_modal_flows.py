from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, Role
from discord.ui import RoleSelect

from core.discord_api.limits import MAX_SELECT_ITEMS
from features.misc.builder.interactive.draft import MAX_ITEMS_PER_MESSAGE, DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.editor import modals as modal_module
from features.misc.builder.interactive.editor.describe import problem_text

# noinspection PyProtectedMember
from features.misc.builder.interactive.editor.modals import (
    ButtonModal,
    ConditionModal,
    FormLookModal,
    MessageContentModal,
    OptionModal,
    QuestionModal,
    RoleOptionsModal,
    _role_select,
)
from features.misc.builder.interactive.messages import role_problem_text, t
from features.misc.builder.interactive.models import Condition, ConditionType, ConfigProblem, PayloadKind, Question
from features.misc.builder.interactive.outgoing.templates import TemplateChoice, TemplateChoices
from features.misc.builder.interactive.roles import RoleProblem
from tests.interactive.screen_support import LANGUAGE


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild.emojis = []
    interaction.user = MagicMock(spec=Member)
    return interaction


def _text(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _role(role_id: int, name: str = "Role") -> MagicMock:
    role = MagicMock(spec=Role)
    role.id, role.name = role_id, name
    return role


def _dropdown() -> ItemDraft:
    return InteractiveLibrary().new_draft(DraftKind.SELECT)


# ------------------------------------------------------------------ pickers and buttons


def test_a_role_picker_offers_the_roles_that_were_chosen_before() -> None:
    guild = MagicMock()
    guild.get_role.side_effect = lambda role_id: _role(role_id) if role_id == 5 else None

    chosen = _role_select(guild, (5, 6), maximum=3)
    empty = _role_select(guild, (6,), maximum=3)
    without_guild = _role_select(None, (5,), maximum=3)

    assert isinstance(chosen, RoleSelect) and [value.id for value in chosen.default_values] == [5]
    assert empty.default_values == [] and without_guild.default_values == []
    assert (chosen.min_values, chosen.max_values) == (1, 3)


async def test_the_link_of_a_link_button_can_be_changed() -> None:
    library = InteractiveLibrary()
    draft = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com/old")
    after = AsyncMock()
    modal = ButtonModal(LANGUAGE, library, DraftKind.LINK, draft, after)
    modal.label_input, modal.emoji_input, modal.url_input = _text("Docs"), _text(""), _text("https://example.com/new")  # type: ignore[assignment]

    await modal.on_submit(_interaction())

    assert draft.url == "https://example.com/new" and after.await_args_list[-1].args[2] is None


async def test_a_restriction_without_anything_to_enter_is_stored_as_it_is() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, draft.config, None, ConditionType.ONCE_PER_USER, None, after)

    await modal.on_submit(_interaction())

    assert draft.config.conditions == [Condition(ConditionType.ONCE_PER_USER)]
    after.assert_awaited_once()


# ------------------------------------------------------------------ the message of an action


def _templates() -> TemplateChoices:
    return TemplateChoices(
        embed=[TemplateChoice("Welcome", "👋", "text", [{"title": "x"}])],
        container=[TemplateChoice("Rules", "📜", "", [{"kind": "text_display", "content": "x"}])],
    )


def _content_modal(**inputs: object) -> tuple[MessageContentModal, AsyncMock]:
    after = AsyncMock()
    modal = MessageContentModal(LANGUAGE, None, _templates(), after)
    modal.text_input = _text("")  # type: ignore[assignment]
    for name, value in inputs.items():
        setattr(modal, name, value)
    return modal, after


async def test_an_embed_template_that_was_deleted_meanwhile_cannot_be_used() -> None:
    modal, after = _content_modal(embed_input=SimpleNamespace(values=["Deleted"]))

    await modal.on_submit(_interaction())

    assert after.await_args_list[-1].args[1:] == (None, t(LANGUAGE, "errors.template_gone"))


async def test_a_container_template_that_was_deleted_meanwhile_cannot_be_used() -> None:
    modal, after = _content_modal(container_input=SimpleNamespace(values=["Deleted"]))

    await modal.on_submit(_interaction())

    assert after.await_args_list[-1].args[1:] == (None, t(LANGUAGE, "errors.template_gone"))


async def test_the_template_that_exists_is_taken_as_the_message() -> None:
    modal, after = _content_modal(embed_input=SimpleNamespace(values=["Welcome"]))
    await modal.on_submit(_interaction())
    payload = after.await_args_list[-1].args[1]
    assert (payload.kind, payload.template_name, payload.text) == (PayloadKind.EMBED, "Welcome", "text")

    modal, after = _content_modal(container_input=SimpleNamespace(values=["Rules"]))
    await modal.on_submit(_interaction())
    payload = after.await_args_list[-1].args[1]
    assert (payload.kind, payload.template_name, payload.text) == (PayloadKind.CONTAINER, "Rules", "")


# ------------------------------------------------------------------ the options of a dropdown


def _option_modal(draft: ItemDraft, option=None, *, label: str = "", emoji: str = "", description: str = ""):  # type: ignore[no-untyped-def]
    after = AsyncMock()
    modal = OptionModal(LANGUAGE, draft, option, after)
    modal.label_input, modal.emoji_input, modal.description_input = _text(label), _text(emoji), _text(description)  # type: ignore[assignment]
    return modal, after


async def test_an_option_is_added_with_its_emoji_and_description() -> None:
    draft = _dropdown()
    modal, after = _option_modal(draft, label=" Red ", emoji="🔥", description=" The red one ")

    await modal.on_submit(_interaction())

    (option,) = draft.options
    assert (option.label, option.emoji, option.description) == ("Red", "🔥", "The red one")
    assert after.await_args_list[-1].args[1:] == (option.key, None)


async def test_an_option_without_emoji_and_description_has_neither() -> None:
    draft = _dropdown()
    modal, _ = _option_modal(draft, label="Red")

    await modal.on_submit(_interaction())

    assert (draft.options[0].emoji, draft.options[0].description) == (None, None)


async def test_an_option_is_changed_where_it_is() -> None:
    draft = _dropdown()
    option = draft.add_option("Red", emoji="🔥")
    modal, after = _option_modal(draft, option, label="Blue", description="Cool")

    await modal.on_submit(_interaction())

    assert (option.label, option.emoji, option.description) == ("Blue", None, "Cool") and len(draft.options) == 1
    assert after.await_args_list[-1].args[1:] == (option.key, None)


async def test_an_emoji_that_is_none_is_refused_and_the_option_stays_as_it_was() -> None:
    draft = _dropdown()
    option = draft.add_option("Red")
    modal, after = _option_modal(draft, option, label="Blue", emoji="not an emoji at all")

    await modal.on_submit(_interaction())

    assert option.label == "Red" and after.await_args_list[-1].args[1:] == (option.key, t(LANGUAGE, "errors.invalid_emoji"))


async def test_an_option_needs_a_text() -> None:
    draft = _dropdown()
    modal, after = _option_modal(draft, label="  ")

    await modal.on_submit(_interaction())

    assert draft.options == [] and after.await_args_list[-1].args[1:] == (None, t(LANGUAGE, "errors.option_label"))


async def test_a_dropdown_that_has_all_the_options_it_may_takes_no_more() -> None:
    draft = _dropdown()
    for number in range(MAX_SELECT_ITEMS):
        draft.add_option(str(number))
    modal, after = _option_modal(draft, label="One too many")

    await modal.on_submit(_interaction())

    assert len(draft.options) == MAX_SELECT_ITEMS
    assert after.await_args_list[-1].args[2] == problem_text(LANGUAGE, ConfigProblem.TOO_MANY_OPTIONS)


# ------------------------------------------------------------------ roles as options


def _roles_modal(draft: ItemDraft, *roles: MagicMock) -> tuple[RoleOptionsModal, AsyncMock]:
    after = AsyncMock()
    modal = RoleOptionsModal(LANGUAGE, draft, after)
    modal.roles_input = SimpleNamespace(values=list(roles))  # type: ignore[assignment]
    return modal, after


@pytest.fixture
def allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(modal_module, "role_problem", lambda role, member, bot: None)


async def test_every_chosen_role_becomes_an_option_named_after_it(allowed: None) -> None:
    draft = _dropdown()
    modal, after = _roles_modal(draft, _role(1, "Red"), _role(2, "x" * 150))

    await modal.on_submit(_interaction())

    assert [(option.label[:5], option.role_id) for option in draft.options] == [("Red", 1), ("xxxxx", 2)]
    assert len(draft.options[1].label) == 100 and after.await_args_list[-1].args[1:] == (draft.options[1].key, None)


async def test_roles_that_are_offered_already_are_not_added_again(allowed: None) -> None:
    draft = _dropdown()
    draft.add_option("Red", role_id=1)
    modal, after = _roles_modal(draft, _role(1, "Red"), _role(2, "Blue"))

    await modal.on_submit(_interaction())

    assert [option.role_id for option in draft.options] == [1, 2]


async def test_choosing_only_roles_that_are_offered_already_adds_nothing(allowed: None) -> None:
    draft = _dropdown()
    draft.add_option("Red", role_id=1)
    modal, after = _roles_modal(draft, _role(1, "Red"))

    await modal.on_submit(_interaction())

    assert len(draft.options) == 1 and after.await_args_list[-1].args[1:] == (None, None)


async def test_a_role_that_may_not_be_handed_out_is_refused_and_nothing_is_added(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(
        modal_module, "role_problem", lambda role, member, bot: RoleProblem.MANAGED if role.id == 2 else None
    )
    draft = _dropdown()
    modal, after = _roles_modal(draft, _role(1), _role(2))

    await modal.on_submit(_interaction())

    assert draft.options == []
    assert after.await_args_list[-1].args[1:] == (None, role_problem_text(LANGUAGE, RoleProblem.MANAGED, 2))


async def test_more_roles_than_the_dropdown_has_room_for_are_refused(allowed: None) -> None:
    draft = _dropdown()
    for number in range(MAX_SELECT_ITEMS - 1):
        draft.add_option(str(number))
    modal, after = _roles_modal(draft, _role(1), _role(2))

    await modal.on_submit(_interaction())

    assert len(draft.options) == MAX_SELECT_ITEMS - 1
    assert after.await_args_list[-1].args[2] == problem_text(LANGUAGE, ConfigProblem.TOO_MANY_OPTIONS)


# ------------------------------------------------------------------ forms


async def test_a_form_cannot_be_created_when_the_message_has_all_the_buttons_it_may_have() -> None:
    library = InteractiveLibrary()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        library.new_draft(DraftKind.BUTTON, label=str(number))
    after = AsyncMock()
    modal = FormLookModal(LANGUAGE, library, None, after)
    modal.title_input = _text("Survey")  # type: ignore[assignment]

    await modal.on_submit(_interaction())

    assert not any(draft.kind is DraftKind.FORM for draft in library.items.values())
    assert after.await_args_list[-1].args[1:] == (None, t(LANGUAGE, "errors.library_full"))


def _question_modal(draft: ItemDraft, **inputs: object) -> tuple[QuestionModal, AsyncMock]:
    after = AsyncMock()
    modal = QuestionModal(LANGUAGE, draft, None, after)
    modal.label_input, modal.hint_input, modal.length_input = _text("Name?"), _text(""), _text("")  # type: ignore[assignment]
    modal.format_input, modal.required_input = _text("short"), _text("yes")  # type: ignore[assignment]
    for name, value in inputs.items():
        setattr(modal, name, value)
    return modal, after


@pytest.mark.parametrize(
    "inputs",
    [
        {"label_input": _text("x" * 100)},  # more than Discord takes as the label of a field
        {"hint_input": _text("x" * 200)},  # more than Discord takes as its hint
    ],
)
async def test_a_question_that_does_not_fit_what_discord_allows_is_refused(inputs: dict[str, object]) -> None:
    form = InteractiveLibrary().new_draft(DraftKind.FORM, label="Survey")
    modal, after = _question_modal(form, **inputs)

    await modal.on_submit(_interaction())

    assert form.questions == []
    assert after.await_args_list[-1].args[1:] == (None, problem_text(LANGUAGE, ConfigProblem.INVALID_QUESTION))


async def test_a_good_question_is_added_to_the_form() -> None:
    form = InteractiveLibrary().new_draft(DraftKind.FORM, label="Survey")
    modal, after = _question_modal(
        form, length_input=_text("2-30"), format_input=_text("paragraph"), required_input=_text("no")
    )

    await modal.on_submit(_interaction())

    assert form.questions == [
        Question(label="Name?", placeholder=None, paragraph=True, required=False, min_length=2, max_length=30)
    ]
    assert after.await_args_list[-1].args[1:] == (0, None)
