from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Label

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary
from features.misc.builder.interactive.editor.describe import (
    ACTION_EMOJIS,
    ACTION_GROUPS,
    CONDITION_EMOJIS,
    action_group_options,
    action_type_options,
    condition_type_options,
    describe_action,
    describe_condition,
    describe_draft,
)
from features.misc.builder.interactive.editor.modals import (
    ButtonModal,
    ConditionModal,
    MessageContentModal,
    OptionModal,
    RoleOptionsModal,
    SelectLookModal,
)
from features.misc.builder.interactive.messages import t
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
)
from features.misc.builder.interactive.outgoing.templates import TemplateChoice, TemplateChoices
from tests.interactive.screen_support import input_label

MODAL_CONDITIONS = [condition for condition in ConditionType if condition is not ConditionType.ONCE_PER_USER]


def _guild() -> MagicMock:
    guild = MagicMock()
    guild.get_role.return_value = None
    return guild


LABEL_COMPONENT = 18


def _label_on_an_input_inside_a_label(modal) -> list[str]:  # type: ignore[no-untyped-def]
    """What Discord would refuse in the payload of the modal: an input inside a `Label` that has a label of its own
    (the question is the text of the `Label`). It says "Cannot set label on a TextInput in a Label component"."""
    return [
        str(component["component"]["label"])
        for component in modal.to_components()
        if component["type"] == LABEL_COMPONENT and component["component"].get("label") is not None
    ]


def test_a_label_on_an_input_inside_a_label_is_noticed() -> None:
    modal = discord.ui.Modal(title="Broken")
    modal.add_item(Label(text="Question", component=discord.ui.TextInput(label="Question again")))

    assert _label_on_an_input_inside_a_label(modal) == ["Question again"]

    fixed = discord.ui.Modal(title="Fixed")
    fixed.add_item(Label(text="Question", component=discord.ui.TextInput()))
    assert _label_on_an_input_inside_a_label(fixed) == []


def _check_modal(modal) -> None:  # type: ignore[no-untyped-def]
    assert 0 < len(modal.title) <= 45
    assert _label_on_an_input_inside_a_label(modal) == []
    for child in modal.children:
        if isinstance(child, Label):
            assert 0 < len(child.text) <= 45, child.text
            assert child.description is None or len(child.description) <= 100
        else:
            assert len(input_label(child) or "") <= 45, input_label(child)
            assert child.placeholder is None or len(child.placeholder) <= 100


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_modal_fits_discords_limits(language: SupportedLanguage) -> None:
    after = AsyncMock()
    library = InteractiveLibrary()
    draft = library.new_draft(DraftKind.BUTTON, label="x")
    draft.config.actions.append(Action(ActionType.ROLE_ADD, roles=(1,)))
    draft.config.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(1,)))

    for kind in (DraftKind.LINK, DraftKind.BUTTON):
        _check_modal(ButtonModal(language, library, kind, None, after))
    templates = TemplateChoices(
        embed=[TemplateChoice("Welcome", "👋", "text", [{"title": "x"}])],
        container=[TemplateChoice("Rules", "📜", "", [{"kind": "text_display", "content": "x"}])],
    )
    _check_modal(MessageContentModal(language, None, templates, after))
    _check_modal(MessageContentModal(language, None, TemplateChoices(), after))
    for condition_type in MODAL_CONDITIONS:
        _check_modal(ConditionModal(language, draft.config, _guild(), condition_type, None, after))

    select = library.new_draft(DraftKind.SELECT)
    option = select.add_option("Red")
    _check_modal(SelectLookModal(language, select, after))
    _check_modal(OptionModal(language, select, None, after))
    _check_modal(OptionModal(language, select, option, after))
    _check_modal(RoleOptionsModal(language, select, after))


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_enum_member_has_its_texts_in_every_language(language: SupportedLanguage) -> None:
    for action_type in ActionType:
        assert action_type in ACTION_EMOJIS
        for key in ("action_name", "action_help", "action"):
            for count in (1, 2):  # the wording for one role and for several
                text = t(
                    language, f"editor.{key}.{action_type.value}", count=count, roles="", message="", channel="", form=""
                )
                assert "builder.interactive" not in text
    for condition_type in ConditionType:
        assert condition_type in CONDITION_EMOJIS
        for key in ("condition_name", "condition_help"):
            assert "builder.interactive" not in t(language, f"editor.{key}.{condition_type.value}")
    for problem in ConfigProblem:
        for count in (1, 2):
            text = t(language, f"editor.problems.{problem.value}", count=count, max=5, max_conditions=3, roles="")
            assert "builder.interactive" not in text


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_dropdown_options_fit_discords_limits(language: SupportedLanguage) -> None:
    options = [*action_type_options(language), *action_group_options(language), *condition_type_options(language, set())]

    assert len(options) == len(ActionType) + len(ACTION_GROUPS) + len(ConditionType)
    for option in options:
        assert 0 < len(option.label) <= 100
        assert option.description is None or len(option.description) <= 100
    assert condition_type_options(language, set(ConditionType)) == []


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_a_button_is_described_in_full(language: SupportedLanguage) -> None:
    library = InteractiveLibrary()
    draft = library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮")
    draft.config.actions += [
        Action(ActionType.ROLE_ADD, roles=(1, 2)),
        Action(ActionType.ROLE_SET, roles=(3, 4)),
    ]
    draft.config.conditions += [
        Condition(ConditionType.ROLE_REQUIRED, roles=(5,), match_all=True),
        Condition(ConditionType.PERMISSIONS, permissions=("manage_messages", "kick_members")),
        Condition(ConditionType.ACCOUNT_AGE, amount=30),
        Condition(ConditionType.ONCE_PER_USER),
    ]

    text = describe_draft(language, draft, placement=None)

    assert "<@&1>, <@&2>" in text and "<@&4>" in text and "30" in text
    assert "{" not in text and "builder.interactive" not in text
    assert describe_action(language, draft.config.actions[0]) in text
    assert describe_condition(language, draft.config.conditions[1]) in text

    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    assert "https://example.com" in describe_draft(language, link, placement="x")
