import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.conditions import ConditionFailure
from features.misc.builder.interactive.editor.describe import describe_condition
from features.misc.builder.interactive.messages import (
    condition_failure_text,
    permission_names,
    role_plan_text,
    role_problem_text,
)
from features.misc.builder.interactive.models import Condition, ConditionType
from features.misc.builder.interactive.roles import RolePlan, RoleProblem

LANGUAGES = list(SupportedLanguage)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(
    "condition",
    [
        Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2)),
        Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2), match_all=True),
        Condition(ConditionType.ROLE_FORBIDDEN, roles=(1,)),
        Condition(ConditionType.PERMISSIONS, permissions=("manage_messages", "kick_members")),
        Condition(ConditionType.ACCOUNT_AGE, amount=1),
        Condition(ConditionType.ACCOUNT_AGE, amount=30),
        Condition(ConditionType.MEMBER_AGE, amount=1),
        Condition(ConditionType.MEMBER_AGE, amount=30),
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
    ],
)
def test_every_condition_has_a_translated_text(language: SupportedLanguage, condition: Condition) -> None:
    text = condition_failure_text(language, ConditionFailure(condition, remaining=3))

    assert text and "builder.interactive" not in text and "{" not in text


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("problem", list(RoleProblem))
def test_every_role_problem_has_a_translated_text(language: SupportedLanguage, problem: RoleProblem) -> None:
    text = role_problem_text(language, problem, 123)

    assert text and "builder.interactive" not in text and "{" not in text


def test_the_plural_form_follows_the_amount() -> None:
    def age(days: int) -> str:
        return condition_failure_text(
            SupportedLanguage.ENGLISH, ConditionFailure(Condition(ConditionType.ACCOUNT_AGE, amount=days))
        )

    assert "1` day old" in age(1)
    assert "2` days old" in age(2)


def test_the_role_summary_lists_each_kind_of_change() -> None:
    text = role_plan_text(SupportedLanguage.ENGLISH, RolePlan(add=(1,), remove=(2,), skipped=(3,)))

    assert text.count("\n") == 2
    assert "<@&1>" in text and "<@&2>" in text and "<@&3>" in text


@pytest.mark.parametrize(
    ("language", "plan", "expected"),
    [
        (SupportedLanguage.ENGLISH, RolePlan(add=(1,)), "**Added role:**"),
        (SupportedLanguage.ENGLISH, RolePlan(add=(1, 2)), "**Added roles:**"),
        (SupportedLanguage.ENGLISH, RolePlan(remove=(1,)), "**Removed role:**"),
        (SupportedLanguage.ENGLISH, RolePlan(remove=(1, 2)), "**Removed roles:**"),
        (SupportedLanguage.GERMAN, RolePlan(add=(1,)), "Dir wurde folgende Rolle **hinzugefügt:**"),
        (SupportedLanguage.GERMAN, RolePlan(add=(1, 2)), "Dir wurden folgende Rollen **hinzugefügt:**"),
        (SupportedLanguage.GERMAN, RolePlan(remove=(1,)), "Dir wurde folgende Rolle **entfernt:**"),
        (SupportedLanguage.GERMAN, RolePlan(remove=(1, 2)), "Dir wurden folgende Rollen **entfernt:**"),
    ],
)
def test_the_role_summary_uses_the_singular_for_one_role_and_the_plural_for_more(
    language: SupportedLanguage, plan: RolePlan, expected: str
) -> None:
    assert expected in role_plan_text(language, plan)


def test_each_kind_of_change_counts_its_own_roles() -> None:
    text = role_plan_text(SupportedLanguage.ENGLISH, RolePlan(add=(1, 2), remove=(3,)))

    assert "**Added roles:** <@&1>, <@&2>" in text and "**Removed role:** <@&3>" in text


def test_an_unchanged_member_is_told_so() -> None:
    assert "Nothing changed" in role_plan_text(SupportedLanguage.ENGLISH, RolePlan())


def test_permissions_are_named_in_capitals_each_in_its_own_code_span() -> None:
    names = ("manage_guild", "administrator", "mention_everyone")

    assert permission_names(SupportedLanguage.ENGLISH, names) == (
        "`MANAGE SERVER`, `ADMINISTRATOR`, `MENTION @EVERYONE, @HERE AND ALL ROLES`"
    )
    german = permission_names(SupportedLanguage.GERMAN, names)
    assert german.startswith("`SERVER VERWALTEN`, `ADMINISTRATOR`, `@EVERYONE, @HERE UND ALLE ROLLEN ERWÄHNEN`")
    assert permission_names(SupportedLanguage.GERMAN, ()) == ""


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_permissions_of_a_condition_are_shown_the_same_way_to_the_user_and_the_creator(
    language: SupportedLanguage,
) -> None:
    condition = Condition(ConditionType.PERMISSIONS, permissions=("manage_guild", "manage_messages"))
    expected = permission_names(language, condition.permissions)

    failure = condition_failure_text(language, ConditionFailure(condition))
    line = describe_condition(language, condition)

    assert expected in failure and expected in line
    assert "``" not in failure and "``" not in line  # not wrapped in a second code span
    assert expected.count("`") == 4


def test_the_german_names_follow_discords_own() -> None:
    line = describe_condition(
        SupportedLanguage.GERMAN, Condition(ConditionType.PERMISSIONS, permissions=("manage_guild", "moderate_members"))
    )

    assert "`SERVER VERWALTEN`" in line and "`MITGLIEDER IN AUSZEIT SCHICKEN`" in line
