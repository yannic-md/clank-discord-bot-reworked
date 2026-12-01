import json
from pathlib import Path

import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.conditions import ConditionFailure
from features.misc.builder.interactive.editor.action_screens import role_sections, type_line, type_options
from features.misc.builder.interactive.editor.describe import (
    action_help,
    action_name,
    conflict_text,
    describe_action,
    describe_condition,
    problem_text,
)
from features.misc.builder.interactive.messages import condition_failure_text, role_plan_text
from features.misc.builder.interactive.models import Action, ActionType, Condition, ConditionType, ConfigProblem
from features.misc.builder.interactive.roles import RolePlan

DE, EN = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
LOCALES = Path(__file__).resolve().parents[3] / "locales"
ROLE_TYPES = (ActionType.ROLE_ADD, ActionType.ROLE_REMOVE, ActionType.ROLE_TOGGLE, ActionType.ROLE_SET)
ROLE_PROBLEMS = (
    ConfigProblem.CONFLICTING_ROLE_ACTIONS,
    ConfigProblem.ADDS_REQUIRED_ROLE,
    ConfigProblem.REMOVES_FORBIDDEN_ROLE,
    ConfigProblem.CONFLICTING_ROLES,
)


def _locale(language: SupportedLanguage) -> dict:
    return json.loads((LOCALES / language.value / "builder" / "interactive.json").read_text(encoding="utf8"))


# ------------------------------------------------------------------ the names of the actions


@pytest.mark.parametrize(
    ("language", "action_type", "one", "several"),
    [
        (DE, ActionType.ROLE_ADD, "Rolle hinzufügen", "Rollen hinzufügen"),
        (DE, ActionType.ROLE_REMOVE, "Rolle entfernen", "Rollen entfernen"),
        (DE, ActionType.ROLE_TOGGLE, "Rolle umschalten", "Rollen umschalten"),
        (DE, ActionType.ROLE_SET, "Rolle festlegen", "Rollen festlegen"),
        (EN, ActionType.ROLE_ADD, "Add role", "Add roles"),
        (EN, ActionType.ROLE_REMOVE, "Remove role", "Remove roles"),
        (EN, ActionType.ROLE_TOGGLE, "Toggle role", "Toggle roles"),
        (EN, ActionType.ROLE_SET, "Set role", "Set roles"),
    ],
)
def test_the_name_of_a_role_action_follows_how_many_roles_it_has(
    language: SupportedLanguage, action_type: ActionType, one: str, several: str
) -> None:
    assert action_name(language, action_type, 1) == one
    assert action_name(language, action_type, 2) == several
    assert action_name(language, action_type, 0) == several  # none yet: the roles are still to be chosen
    assert action_name(language, action_type) == several


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_what_a_role_action_does_is_worded_for_one_role_too(language: SupportedLanguage) -> None:
    for action_type in ROLE_TYPES:
        assert action_help(language, action_type, 1) != action_help(language, action_type, 2)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_other_actions_do_not_care_about_roles(language: SupportedLanguage) -> None:
    for action_type in (ActionType.REPLY, ActionType.DM_USER, ActionType.SEND_CHANNEL, ActionType.DELETE_MESSAGE):
        assert action_name(language, action_type, 1) == action_name(language, action_type, 2)


def test_the_type_dropdown_of_the_role_screen_follows_the_chosen_roles() -> None:
    one = type_options(DE, ROLE_TYPES, ActionType.ROLE_ADD, 1)
    several = type_options(DE, ROLE_TYPES, ActionType.ROLE_ADD, 3)
    none = type_options(DE, ROLE_TYPES, ActionType.ROLE_ADD)

    assert [option.label for option in one] == ["Rolle hinzufügen", "Rolle entfernen", "Rolle umschalten", "Rolle festlegen"]
    assert [option.label for option in several] == [
        "Rollen hinzufügen",
        "Rollen entfernen",
        "Rollen umschalten",
        "Rollen festlegen",
    ]
    assert [option.label for option in none] == [option.label for option in several]
    assert all(len(option.description or "") <= 100 for option in [*one, *several])


def test_the_type_and_the_roles_on_the_role_screen_are_singular_for_one_role() -> None:
    one = role_sections(DE, Action(ActionType.ROLE_ADD, roles=(1,)))
    several = role_sections(DE, Action(ActionType.ROLE_ADD, roles=(1, 2)))
    none = role_sections(DE, Action(ActionType.ROLE_ADD))

    assert (one[0].lines, one[1].name) == (["`ROLLE HINZUFÜGEN`"], "Rolle")
    assert (several[0].lines, several[1].name) == (["`ROLLEN HINZUFÜGEN`"], "Rollen")
    assert (none[0].lines, none[1].name) == (["`ROLLEN HINZUFÜGEN`"], "Rollen")
    assert type_line(EN, Action(ActionType.ROLE_TOGGLE, roles=(5,))) == "`TOGGLE ROLE`"


# ------------------------------------------------------------------ the lines of the actions and conditions


@pytest.mark.parametrize(
    ("action_type", "one", "several"),
    [
        (ActionType.ROLE_ADD, "Rolle hinzufügen: <@&1>", "Rollen hinzufügen: <@&1>, <@&2>"),
        (ActionType.ROLE_REMOVE, "Rolle entfernen: <@&1>", "Rollen entfernen: <@&1>, <@&2>"),
        (ActionType.ROLE_TOGGLE, "Rolle umschalten: <@&1>", "Rollen umschalten: <@&1>, <@&2>"),
        (ActionType.ROLE_SET, "Rolle festlegen: <@&1>", "Rollen festlegen: <@&1>, <@&2>"),
    ],
)
def test_the_line_of_a_role_action_follows_how_many_roles_it_has(action_type: ActionType, one: str, several: str) -> None:
    assert describe_action(DE, Action(action_type, roles=(1,))) == one
    assert describe_action(DE, Action(action_type, roles=(1, 2))) == several


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_line_of_a_role_action_has_its_roles_in_both_forms(language: SupportedLanguage) -> None:
    for action_type in ROLE_TYPES:
        assert "<@&1>" in describe_action(language, Action(action_type, roles=(1,)))
        assert "<@&2>" in describe_action(language, Action(action_type, roles=(1, 2)))


def test_the_line_of_a_condition_follows_how_many_roles_it_has() -> None:
    def required(*roles: int, match_all: bool = False) -> str:
        return describe_condition(DE, Condition(ConditionType.ROLE_REQUIRED, roles=roles, match_all=match_all))

    def forbidden(*roles: int) -> str:
        return describe_condition(DE, Condition(ConditionType.ROLE_FORBIDDEN, roles=roles))

    assert required(1) == "Braucht die Rolle: <@&1>" and required(1, match_all=True) == "Braucht die Rolle: <@&1>"
    assert required(1, 2) == "Braucht eine Rolle von: <@&1>, <@&2>"
    assert required(1, 2, match_all=True) == "Braucht Rollen: <@&1>, <@&2>"
    assert forbidden(1) == "Gesperrte Rolle: <@&1>" and forbidden(1, 2) == "Gesperrte Rollen: <@&1>, <@&2>"


# ------------------------------------------------------------------ what the people who click read


def test_a_missing_role_is_named_in_the_singular_for_one_role() -> None:
    def failure(*roles: int, match_all: bool = False) -> str:
        condition = Condition(ConditionType.ROLE_REQUIRED, roles=roles, match_all=match_all)
        return condition_failure_text(DE, ConditionFailure(condition))

    assert "Du brauchst diese Rolle" in failure(1) and "Du brauchst diese Rolle" in failure(1, match_all=True)
    assert "mindestens eine dieser Rollen" in failure(1, 2)
    assert "alle diese Rollen" in failure(1, 2, match_all=True)
    assert "Rolle fehlt:" in failure(1) and "Rollen fehlen:" in failure(1, 2, match_all=True)


def test_a_blocking_role_is_named_in_the_singular_for_one_role() -> None:
    def failure(*roles: int) -> str:
        return condition_failure_text(DE, ConditionFailure(Condition(ConditionType.ROLE_FORBIDDEN, roles=roles)))

    assert "solange du diese Rolle hast" in failure(1)
    assert "solange du eine dieser Rollen hast" in failure(1, 2)


def test_roles_the_bot_cannot_manage_are_reported_in_the_singular_for_one_role() -> None:
    assert "diese Rolle nicht verwalten" in role_plan_text(DE, RolePlan(skipped=(1,)))
    assert "diese Rollen nicht verwalten" in role_plan_text(DE, RolePlan(skipped=(1, 2)))
    assert "this role" in role_plan_text(EN, RolePlan(skipped=(1,)))
    assert "these roles" in role_plan_text(EN, RolePlan(skipped=(1, 2)))


# ------------------------------------------------------------------ the problems


def _add(*roles: int) -> Action:
    return Action(ActionType.ROLE_ADD, roles=roles)


def _remove(*roles: int) -> Action:
    return Action(ActionType.ROLE_REMOVE, roles=roles)


def _required(*roles: int) -> Condition:
    return Condition(ConditionType.ROLE_REQUIRED, roles=roles, match_all=True)


def _forbidden(*roles: int) -> Condition:
    return Condition(ConditionType.ROLE_FORBIDDEN, roles=roles)


@pytest.mark.parametrize(
    ("problem", "several", "one", "titles"),
    [
        (
            ConfigProblem.CONFLICTING_ROLE_ACTIONS,
            ([_add(1, 2), _remove(1, 2)], []),
            ([_add(1, 2), _remove(2)], []),
            ("Roles Used Twice", "Role Used Twice"),
        ),
        (
            ConfigProblem.ADDS_REQUIRED_ROLE,
            ([_add(1, 2)], [_required(1, 2)]),
            ([_add(1, 3)], [_required(1, 2)]),
            ("Roles Already Held", "Role Already Held"),
        ),
        (
            ConfigProblem.REMOVES_FORBIDDEN_ROLE,
            ([_remove(1, 2)], [_forbidden(1, 2)]),
            ([_remove(1, 3)], [_forbidden(1, 2)]),
            ("Roles Blocked", "Role Blocked"),
        ),
        (
            ConfigProblem.CONFLICTING_ROLES,
            ([], [Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2)), _forbidden(2, 1)]),
            ([], [Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2)), _forbidden(2, 3)]),
            ("Conflicting Roles:", "Conflicting Role:"),
        ),
    ],
)
def test_a_problem_with_roles_names_one_role_or_several(
    problem: ConfigProblem,
    several: tuple[list[Action], list[Condition]],
    one: tuple[list[Action], list[Condition]],
    titles: tuple[str, str],
) -> None:
    many_text = conflict_text(EN, problem, actions=several[0], conditions=several[1])
    one_text = conflict_text(EN, problem, actions=one[0], conditions=one[1])

    assert titles[0] in many_text and "<@&1>, <@&2>" in many_text.replace("<@&2>, <@&1>", "<@&1>, <@&2>")
    assert titles[1] in one_text and titles[0] not in one_text


def test_the_german_problems_name_the_role_or_the_roles() -> None:
    def text(problem: ConfigProblem, *roles: int) -> str:
        return problem_text(DE, problem, count=len(roles), roles=", ".join(f"<@&{role}>" for role in roles))

    assert "**Rolle schon vorhanden:**" in text(ConfigProblem.ADDS_REQUIRED_ROLE, 1)
    assert "hat die Rolle <@&1> bereits" in text(ConfigProblem.ADDS_REQUIRED_ROLE, 1)
    assert "**Rollen schon vorhanden:**" in text(ConfigProblem.ADDS_REQUIRED_ROLE, 1, 2)
    assert "hat die Rollen <@&1>, <@&2> bereits" in text(ConfigProblem.ADDS_REQUIRED_ROLE, 1, 2)
    assert "Wer die Rolle <@&1> hat" in text(ConfigProblem.REMOVES_FORBIDDEN_ROLE, 1)
    assert "Wer eine der Rollen <@&1>, <@&2> hat" in text(ConfigProblem.REMOVES_FORBIDDEN_ROLE, 1, 2)
    assert "**Widersprüchliche Rolle:**" in text(ConfigProblem.CONFLICTING_ROLES, 1)
    assert "**Rolle doppelt:**" in text(ConfigProblem.CONFLICTING_ROLE_ACTIONS, 1)
    assert "**Rollen doppelt:**" in text(ConfigProblem.CONFLICTING_ROLE_ACTIONS, 1, 2)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_a_problem_without_a_known_role_uses_the_wording_for_several(language: SupportedLanguage) -> None:
    for problem in ROLE_PROBLEMS:
        assert problem_text(language, problem) == problem_text(language, problem, count=2)


# ------------------------------------------------------------------ the locale files


ONE_AND_SEVERAL = (
    "conditions.role_required.any",
    "conditions.role_required.all",
    "conditions.role_forbidden",
    "result.skipped",
    "editor.action_name.role_add",
    "editor.action_name.role_remove",
    "editor.action_name.role_toggle",
    "editor.action_name.role_set",
    "editor.action_help.role_add",
    "editor.action_help.role_remove",
    "editor.action_help.role_toggle",
    "editor.action_help.role_set",
    "editor.action.role_add",
    "editor.action.role_remove",
    "editor.action.role_toggle",
    "editor.action.role_set",
    "editor.condition.role_required.any",
    "editor.condition.role_required.all",
    "editor.condition.role_forbidden",
    "editor.problems.conflicting_role_actions",
    "editor.problems.adds_required_role",
    "editor.problems.removes_forbidden_role",
    "editor.problems.conflicting_roles",
    "action_screen.section.roles",
)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_text_about_roles_has_a_form_for_one_and_a_form_for_several(language: SupportedLanguage) -> None:
    for dotted in ONE_AND_SEVERAL:
        node = _locale(language)
        for part in dotted.split("."):
            node = node[part]
        assert set(node) == {"one", "other"}, dotted
        assert node["one"].strip() and node["other"].strip(), dotted
        if "{roles}" in node["other"]:
            assert "{roles}" in node["one"], dotted  # the form for one role still names it
