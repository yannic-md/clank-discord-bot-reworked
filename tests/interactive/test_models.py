import discord

from features.misc.builder.interactive.models import (
    CONDITION_PERMISSIONS,
    MAX_ACTIONS_PER_ITEM,
    MAX_CONDITIONS_PER_ITEM,
    MAX_ROLES_PER_ACTION,
    MODERATOR_PERMISSIONS,
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
    ItemConfig,
    OptionConfig,
    SelectConfig,
    conflicting_roles,
    is_restricted,
    validate_config,
    validate_select_config,
)


def _role_add(*roles: int) -> Action:
    return Action(ActionType.ROLE_ADD, roles=roles)


def test_config_survives_a_round_trip() -> None:
    config = ItemConfig(
        actions=[
            _role_add(1, 2),
            Action(ActionType.ROLE_SET, roles=(3, 4)),
        ],
        conditions=[
            Condition(ConditionType.ROLE_REQUIRED, roles=(7,), match_all=True),
            Condition(ConditionType.PERMISSIONS, permissions=("manage_messages",)),
            Condition(ConditionType.ACCOUNT_AGE, amount=30),
            Condition(ConditionType.ONCE_PER_USER),
        ],
    )

    assert ItemConfig.from_data(config.to_data()) == config


def test_unusable_stored_data_is_dropped_instead_of_failing() -> None:
    data = {
        "actions": [{"type": "no_such_action"}, "garbage", {"type": "role_add", "roles": [1, "x", True, 1, 2]}],
        "conditions": [{"type": "cooldown", "amount": "ten"}, 5],
    }

    config = ItemConfig.from_data(data)

    assert config.actions == [_role_add(1, 2)]
    assert config.conditions == [Condition(ConditionType.COOLDOWN, amount=0)]
    assert ItemConfig.from_data("not a dict") == ItemConfig()


def test_a_valid_config_has_no_problems() -> None:
    config = ItemConfig(actions=[_role_add(1)], conditions=[Condition(ConditionType.ONCE_PER_USER)])

    assert validate_config(config) == []


def test_action_limit_is_five() -> None:
    assert MAX_ACTIONS_PER_ITEM == 5
    within = ItemConfig(actions=[_role_add(role) for role in range(MAX_ACTIONS_PER_ITEM)])
    over = ItemConfig(actions=[_role_add(role) for role in range(MAX_ACTIONS_PER_ITEM + 1)])

    assert validate_config(within) == []
    assert ConfigProblem.TOO_MANY_ACTIONS in validate_config(over)


def test_role_actions_need_roles_within_the_limit() -> None:
    assert validate_config(ItemConfig(actions=[_role_add()])) == [ConfigProblem.ACTION_WITHOUT_ROLES]
    too_many = _role_add(*range(1, MAX_ROLES_PER_ACTION + 2))
    assert validate_config(ItemConfig(actions=[too_many])) == [ConfigProblem.TOO_MANY_ROLES]


def test_set_roles_needs_roles_but_no_group() -> None:
    assert validate_config(ItemConfig(actions=[Action(ActionType.ROLE_SET, roles=(1,))])) == []
    assert validate_config(ItemConfig(actions=[Action(ActionType.ROLE_SET)])) == [ConfigProblem.ACTION_WITHOUT_ROLES]
    assert not hasattr(Action(ActionType.ROLE_SET), "group")


def test_a_stored_set_action_with_an_old_group_loses_it() -> None:
    action = Action.from_data({"type": "role_set", "roles": [3], "group": [3, 4, 5]})

    assert action == Action(ActionType.ROLE_SET, roles=(3,))
    assert "group" not in Action(ActionType.ROLE_SET, roles=(3,)).to_data()


def test_conditions_are_validated() -> None:
    config = ItemConfig(
        conditions=[
            Condition(ConditionType.ROLE_REQUIRED),
            Condition(ConditionType.COOLDOWN, amount=0),
            Condition(ConditionType.COOLDOWN, amount=5),
        ]
    )

    assert validate_config(config) == [
        ConfigProblem.DUPLICATE_CONDITION,
        ConfigProblem.CONDITION_WITHOUT_ROLES,
        ConfigProblem.CONDITION_INVALID_AMOUNT,
    ]
    unknown = ItemConfig(conditions=[Condition(ConditionType.PERMISSIONS, permissions=("not_a_permission",))])
    assert validate_config(unknown) == [ConfigProblem.CONDITION_WITHOUT_PERMISSIONS]


def test_an_item_has_at_most_three_conditions() -> None:
    three = [
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
        Condition(ConditionType.ACCOUNT_AGE, amount=7),
    ]

    assert MAX_CONDITIONS_PER_ITEM == 3
    assert validate_config(ItemConfig(conditions=three)) == []
    four = [*three, Condition(ConditionType.MEMBER_AGE, amount=7)]
    assert validate_config(ItemConfig(conditions=four)) == [ConfigProblem.TOO_MANY_CONDITIONS]


def test_every_listed_permission_can_be_chosen_and_the_list_fits_a_dropdown() -> None:
    assert len(set(CONDITION_PERMISSIONS)) == len(CONDITION_PERMISSIONS) <= 25
    assert set(MODERATOR_PERMISSIONS) <= set(CONDITION_PERMISSIONS)
    for name in CONDITION_PERMISSIONS:
        assert hasattr(discord.Permissions, name), name
        config = ItemConfig(conditions=[Condition(ConditionType.PERMISSIONS, permissions=(name,))])
        assert validate_config(config) == []


def test_only_conditions_that_exclude_ordinary_members_count_as_a_restriction() -> None:
    moderator = Condition(ConditionType.PERMISSIONS, permissions=("manage_messages", "kick_members"))
    everyone_has_it = Condition(ConditionType.PERMISSIONS, permissions=("send_messages",))
    mixed = Condition(ConditionType.PERMISSIONS, permissions=("manage_messages", "add_reactions"))

    assert is_restricted([moderator]) and is_restricted([Condition(ConditionType.ROLE_REQUIRED, roles=(1,))])
    assert not is_restricted([everyone_has_it]) and not is_restricted([mixed])  # one permission anyone has lets all in
    assert not is_restricted([Condition(ConditionType.PERMISSIONS)]) and not is_restricted([])
    deleting = ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)], conditions=[everyone_has_it])
    assert validate_config(deleting) == [ConfigProblem.DELETE_WITHOUT_RESTRICTION]


def test_a_role_cannot_be_both_required_and_forbidden() -> None:
    required = Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2))
    forbidden = Condition(ConditionType.ROLE_FORBIDDEN, roles=(2, 3))

    assert validate_config(ItemConfig(conditions=[required, forbidden])) == [ConfigProblem.CONFLICTING_ROLES]
    assert conflicting_roles([required, forbidden]) == [2]
    assert conflicting_roles([forbidden, required]) == [2]  # whichever comes first
    assert validate_config(ItemConfig(conditions=[required, Condition(ConditionType.ROLE_FORBIDDEN, roles=(3,))])) == []


def test_the_clash_counts_whether_one_or_all_of_the_required_roles_are_needed() -> None:
    required = Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2), match_all=True)
    forbidden = Condition(ConditionType.ROLE_FORBIDDEN, roles=(1,))

    assert validate_config(ItemConfig(conditions=[required, forbidden])) == [ConfigProblem.CONFLICTING_ROLES]


def test_an_option_cannot_clash_with_the_conditions_of_its_dropdown_either_way() -> None:
    dropdown = [Condition(ConditionType.ROLE_FORBIDDEN, roles=(7,))]
    option = ItemConfig(conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(7,))])

    assert validate_config(option, inherited=dropdown) == [ConfigProblem.CONFLICTING_ROLES]
    select = SelectConfig(conditions=dropdown, options=[OptionConfig("o1", option)])
    assert ConfigProblem.CONFLICTING_ROLES in validate_select_config(select)
    assert (
        validate_config(ItemConfig(conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(8,))]), inherited=dropdown)
        == []
    )
