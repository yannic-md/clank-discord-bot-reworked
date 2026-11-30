import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Member, Role

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import MAX_ITEMS_PER_MESSAGE, DraftKind, InteractiveLibrary
from features.misc.builder.interactive.editor.modals import ButtonModal, ConditionModal
from features.misc.builder.interactive.models import (
    Condition,
    ConditionType,
)

LANGUAGE = SupportedLanguage.ENGLISH
LOCALES = Path(__file__).resolve().parents[3] / "locales"


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild.emojis = []
    interaction.user = MagicMock(spec=Member)
    return interaction


def _text(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _role(role_id: int) -> MagicMock:
    role = MagicMock(spec=Role)
    role.id = role_id
    return role


def _button_modal(kind: DraftKind, library: InteractiveLibrary, draft=None, *, label="", emoji="", url="", style="primary"):  # type: ignore[no-untyped-def]
    after = AsyncMock()
    modal = ButtonModal(LANGUAGE, library, kind, draft, after)
    modal.label_input = _text(label)  # type: ignore[assignment]
    modal.emoji_input = _text(emoji)  # type: ignore[assignment]
    if kind is DraftKind.LINK:
        modal.url_input = _text(url)  # type: ignore[assignment]
    else:
        modal.style_input = _text(style)  # type: ignore[assignment]
    return modal, after


async def test_a_link_button_is_created() -> None:
    library = InteractiveLibrary()
    modal, after = _button_modal(DraftKind.LINK, library, label="Docs", url="https://example.com/docs")

    await modal.on_submit(_interaction())

    draft = library.ordered()[0]
    assert (draft.label, draft.url, draft.is_link) == ("Docs", "https://example.com/docs", True)
    after.assert_awaited_once()
    assert after.await_args_list[-1].args[1:] == (draft.id, None)


async def test_a_button_is_created_with_its_colour() -> None:
    library = InteractiveLibrary()
    modal, after = _button_modal(DraftKind.BUTTON, library, label="Gamer", style="danger")

    await modal.on_submit(_interaction())

    assert library.ordered()[0].style is ButtonStyle.danger
    assert after.await_args_list[-1].args[2] is None


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"label": "x", "emoji": "not an emoji at all"}, "Invalid Emoji"),
        ({"label": "", "emoji": ""}, "Empty Button"),
        ({"label": "x", "url": "not a url"}, "Invalid Link"),
        ({"label": "x", "url": "https://example.com/" + "a" * 493}, "Invalid Link"),  # 513 characters: Discord takes 512
    ],
)
async def test_invalid_link_buttons_are_refused(fields: dict[str, str], problem: str) -> None:
    library = InteractiveLibrary()
    modal, after = _button_modal(DraftKind.LINK, library, **fields)

    await modal.on_submit(_interaction())

    assert library.items == {}
    assert problem in after.await_args_list[-1].args[2]


async def test_a_full_library_refuses_new_buttons_but_not_changes() -> None:
    library = InteractiveLibrary()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        library.new_draft(DraftKind.BUTTON, label=str(number))

    modal, after = _button_modal(DraftKind.BUTTON, library, label="one too many")
    await modal.on_submit(_interaction())
    assert len(library.items) == MAX_ITEMS_PER_MESSAGE
    assert "Limit Reached" in after.await_args_list[-1].args[2]

    existing = library.ordered()[0]
    modal, after = _button_modal(DraftKind.BUTTON, library, existing, label="renamed", style="success")
    await modal.on_submit(_interaction())
    assert (existing.label, existing.style) == ("renamed", ButtonStyle.success)
    assert after.await_args_list[-1].args[2] is None


def _condition_modal(condition_type: ConditionType, draft, **inputs):  # type: ignore[no-untyped-def]
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, draft.config, None, condition_type, None, after)
    for name, value in inputs.items():
        setattr(modal, name, value)
    return modal, after


async def test_conditions_are_stored() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")

    modal, after = _condition_modal(
        ConditionType.ROLE_REQUIRED,
        draft,
        roles_input=SimpleNamespace(values=[_role(7), _role(8)]),
        match_input=SimpleNamespace(value="all"),
    )
    await modal.on_submit(_interaction())
    modal, _ = _condition_modal(ConditionType.ACCOUNT_AGE, draft, amount_input=_text("30"))
    await modal.on_submit(_interaction())

    assert draft.config.conditions == [
        Condition(ConditionType.ROLE_REQUIRED, roles=(7, 8), match_all=True),
        Condition(ConditionType.ACCOUNT_AGE, amount=30),
    ]
    assert after.await_args_list[-1].args[1] is None


@pytest.mark.parametrize("amount", ["abc", "0", "-3", "99999", "", "30 days", "7 Tage", "3.5", "1e3", "٣"])
async def test_an_invalid_number_is_refused(amount: str) -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    modal, after = _condition_modal(ConditionType.COOLDOWN, draft, amount_input=_text(amount))

    await modal.on_submit(_interaction())

    assert draft.config.conditions == []
    assert "Invalid Number" in after.await_args_list[-1].args[1]


async def test_the_same_restriction_cannot_be_added_twice() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    draft.config.conditions.append(Condition(ConditionType.COOLDOWN, amount=5))
    modal, after = _condition_modal(ConditionType.COOLDOWN, draft, amount_input=_text("10"))

    await modal.on_submit(_interaction())

    assert draft.config.conditions == [Condition(ConditionType.COOLDOWN, amount=5)]
    assert "Duplicate" in after.await_args_list[-1].args[1]


@pytest.mark.parametrize(
    ("condition_type", "amount"),
    [(ConditionType.ACCOUNT_AGE, "30"), (ConditionType.MEMBER_AGE, " 7 "), (ConditionType.COOLDOWN, "10")],
)
async def test_a_plain_number_is_taken_as_days_or_seconds(condition_type: ConditionType, amount: str) -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    modal, after = _condition_modal(condition_type, draft, amount_input=_text(amount))

    await modal.on_submit(_interaction())

    assert draft.config.conditions == [Condition(condition_type, amount=int(amount))]
    assert after.await_args_list[-1].args[1] is None


def test_the_number_field_asks_for_at_least_one_digit() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    modal = ConditionModal(LANGUAGE, draft.config, None, ConditionType.ACCOUNT_AGE, None, AsyncMock())

    assert modal.amount_input is not None
    assert (modal.amount_input.min_length, modal.amount_input.max_length) == (1, 5)


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_number_fields_name_their_unit_in_the_question_and_leave_it_out_of_the_example(language: str) -> None:
    amount = json.loads((LOCALES / language / "builder" / "interactive.json").read_text(encoding="utf8"))["modals"][
        "condition"
    ]["amount"]
    days, seconds = ("Tage", "Sekunden") if language == "de" else ("days", "seconds")

    assert days in amount["account_age"] and days in amount["member_age"] and seconds in amount["cooldown"]
    for key in ("account_age", "member_age", "cooldown"):
        example = amount[f"{key}_placeholder"]
        assert not any(word in example.lower() for word in ("tag", "day", "sekund", "second")), example
        assert any(character.isdigit() for character in example)


async def test_a_role_cannot_be_required_and_forbidden_at_once() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    draft.config.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(7, 8)))
    modal, after = _condition_modal(
        ConditionType.ROLE_FORBIDDEN, draft, roles_input=SimpleNamespace(values=[_role(8), _role(9)])
    )

    await modal.on_submit(_interaction())

    assert draft.config.conditions == [Condition(ConditionType.ROLE_REQUIRED, roles=(7, 8))]
    problem = after.await_args_list[-1].args[1]
    assert "Conflicting Role:" in problem and "<@&8>" in problem and "<@&9>" not in problem  # one role clashes


async def test_a_role_that_is_not_required_can_be_forbidden() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    draft.config.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(7,)))
    modal, after = _condition_modal(ConditionType.ROLE_FORBIDDEN, draft, roles_input=SimpleNamespace(values=[_role(9)]))

    await modal.on_submit(_interaction())

    assert [c.type for c in draft.config.conditions] == [ConditionType.ROLE_REQUIRED, ConditionType.ROLE_FORBIDDEN]
    assert after.await_args_list[-1].args[1] is None


async def test_changing_a_condition_into_a_clash_is_refused_too() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="x")
    draft.config.conditions[:] = [
        Condition(ConditionType.ROLE_REQUIRED, roles=(7,)),
        Condition(ConditionType.ROLE_FORBIDDEN, roles=(9,)),
    ]
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, draft.config, None, ConditionType.ROLE_FORBIDDEN, 1, after)
    modal.roles_input = SimpleNamespace(values=[_role(7)])  # type: ignore[assignment]

    await modal.on_submit(_interaction())

    assert draft.config.conditions[1].roles == (9,)
    assert "Conflicting Role:" in after.await_args_list[-1].args[1]


async def test_the_roles_of_a_dropdown_option_cannot_clash_with_those_of_its_dropdown() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.SELECT)
    option = draft.add_option("Red")
    dropdown = [Condition(ConditionType.ROLE_REQUIRED, roles=(7,))]
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, option.config, None, ConditionType.ROLE_FORBIDDEN, None, after, inherited=dropdown)
    modal.roles_input = SimpleNamespace(values=[_role(7)])  # type: ignore[assignment]

    await modal.on_submit(_interaction())

    assert option.config.conditions == [] and "Conflicting Role:" in after.await_args_list[-1].args[1]
