import pytest

from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    FormConfig,
    ItemConfig,
    ItemKind,
    MessagePayload,
    OptionConfig,
    Question,
    SelectConfig,
    SelectMode,
)
from features.misc.builder.interactive.upkeep.feasibility import Possibilities, possible_action, references, sort_out

FACTS = Possibilities(
    roles={1: True, 2: True, 3: False},  # 3 is above the bot; 4 does not exist
    channels={10: True, 11: False},  # 11 is closed to the bot; 12 does not exist
    forms={20},
    unsure_channels={13},
)
HELLO = MessagePayload("Hello")


def _button(*actions: Action) -> dict[str, object]:
    return ItemConfig(actions=list(actions)).to_data()


# ------------------------------------------------------------------ one action


@pytest.mark.parametrize(
    "action_type", [ActionType.ROLE_ADD, ActionType.ROLE_REMOVE, ActionType.ROLE_TOGGLE, ActionType.ROLE_SET]
)
def test_a_role_action_stays_while_the_bot_can_hand_out_one_of_its_roles(action_type: ActionType) -> None:
    action = Action(action_type, roles=(1, 3))

    assert possible_action(action, FACTS, can_delete=True) == action  # 3 is skipped on a click, and may come back


@pytest.mark.parametrize(
    "action_type", [ActionType.ROLE_ADD, ActionType.ROLE_REMOVE, ActionType.ROLE_TOGGLE, ActionType.ROLE_SET]
)
def test_a_role_action_goes_when_the_bot_can_hand_out_none_of_its_roles(action_type: ActionType) -> None:
    assert possible_action(Action(action_type, roles=(3,)), FACTS, can_delete=True) is None
    assert possible_action(Action(action_type, roles=(4,)), FACTS, can_delete=True) is None
    assert possible_action(Action(action_type, roles=(3, 4)), FACTS, can_delete=True) is None
    assert possible_action(Action(action_type, roles=()), FACTS, can_delete=True) is None


def test_roles_that_do_not_exist_are_taken_out_of_a_role_action_and_nothing_else() -> None:
    action = Action(ActionType.ROLE_SET, roles=(4, 1, 3, 5))

    assert possible_action(action, FACTS, can_delete=True) == Action(ActionType.ROLE_SET, roles=(1, 3))


def test_a_message_without_anything_to_send_goes() -> None:
    for action_type in (ActionType.REPLY, ActionType.DM_USER):
        assert possible_action(Action(action_type), FACTS, can_delete=True) is None
        assert possible_action(Action(action_type, payload=MessagePayload("  ")), FACTS, can_delete=True) is None
        assert possible_action(Action(action_type, payload=HELLO), FACTS, can_delete=True) == Action(
            action_type, payload=HELLO
        )


def test_a_channel_message_needs_a_channel_the_bot_can_write_in() -> None:
    def to(channel_id: int | None) -> Action:
        return Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=channel_id)

    assert possible_action(to(10), FACTS, can_delete=True) == to(10)
    assert possible_action(to(11), FACTS, can_delete=True) is None  # closed to the bot
    assert possible_action(to(12), FACTS, can_delete=True) is None  # gone
    assert possible_action(to(None), FACTS, can_delete=True) is None  # a stored action without its channel
    assert possible_action(to(13), FACTS, can_delete=True) == to(13)  # not known - left alone


def test_opening_a_form_needs_the_form() -> None:
    assert possible_action(Action(ActionType.OPEN_FORM, form_id=20), FACTS, can_delete=True) is not None
    assert possible_action(Action(ActionType.OPEN_FORM, form_id=21), FACTS, can_delete=True) is None
    assert possible_action(Action(ActionType.OPEN_FORM), FACTS, can_delete=True) is None


def test_deleting_the_message_needs_the_bot_to_be_able_to() -> None:
    action = Action(ActionType.DELETE_MESSAGE)

    assert possible_action(action, FACTS, can_delete=True) == action
    assert possible_action(action, FACTS, can_delete=False) is None


# ------------------------------------------------------------------ the config of an item


def test_a_button_loses_the_actions_that_are_not_possible_and_keeps_the_others() -> None:
    data = _button(
        Action(ActionType.ROLE_ADD, roles=(4,)),
        Action(ActionType.REPLY, payload=HELLO),
        Action(ActionType.ROLE_REMOVE, roles=(2, 4)),
    )

    outcome = sort_out(ItemKind.BUTTON.value, data, FACTS)

    assert outcome is not None
    new, taken = outcome
    assert ItemConfig.from_data(new).actions == [
        Action(ActionType.REPLY, payload=HELLO),
        Action(ActionType.ROLE_REMOVE, roles=(2,)),
    ]
    assert (taken.actions, taken.roles) == (1, 1)


def test_an_item_that_is_all_right_is_not_touched() -> None:
    data = _button(Action(ActionType.REPLY, payload=HELLO), Action(ActionType.ROLE_ADD, roles=(1, 2)))

    assert sort_out(ItemKind.BUTTON.value, data, FACTS) is None


def test_what_was_sorted_out_does_not_have_to_be_sorted_out_again() -> None:
    data = _button(Action(ActionType.ROLE_ADD, roles=(4,)), Action(ActionType.ROLE_REMOVE, roles=(1, 4)))

    outcome = sort_out(ItemKind.BUTTON.value, data, FACTS)

    assert outcome is not None and sort_out(ItemKind.BUTTON.value, outcome[0], FACTS) is None


def test_a_button_may_end_up_without_any_action() -> None:
    outcome = sort_out(ItemKind.BUTTON.value, _button(Action(ActionType.ROLE_ADD, roles=(4,))), FACTS)

    assert outcome is not None and ItemConfig.from_data(outcome[0]).actions == []


def test_the_conditions_of_an_item_are_not_touched() -> None:
    config = ItemConfig(
        actions=[Action(ActionType.ROLE_ADD, roles=(4,))], conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(4,))]
    )

    outcome = sort_out(ItemKind.BUTTON.value, config.to_data(), FACTS)

    assert outcome is not None
    assert ItemConfig.from_data(outcome[0]).conditions == [Condition(ConditionType.ROLE_REQUIRED, roles=(4,))]


def test_every_option_of_a_dropdown_is_sorted_out_on_its_own() -> None:
    select = SelectConfig(
        options=[
            OptionConfig("a", ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(4,))])),
            OptionConfig("b", ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(1,))])),
            OptionConfig("c", ItemConfig(actions=[Action(ActionType.REPLY, payload=HELLO)])),
        ]
    )

    outcome = sort_out(ItemKind.SELECT.value, select.to_data(), FACTS)

    assert outcome is not None
    options = SelectConfig.from_data(outcome[0]).options
    assert [(option.key, len(option.config.actions)) for option in options] == [("a", 0), ("b", 1), ("c", 1)]
    assert outcome[1].actions == 1


def test_the_options_of_a_role_dropdown_have_no_actions_to_sort_out() -> None:
    select = SelectConfig(mode=SelectMode.ROLES, options=[OptionConfig("a", role_id=4), OptionConfig("b", role_id=1)])

    assert sort_out(ItemKind.SELECT.value, select.to_data(), FACTS) is None


def test_the_actions_of_a_form_are_sorted_out_and_its_questions_stay() -> None:
    form = FormConfig(
        title="Apply",
        questions=[Question("Name?")],
        actions=[Action(ActionType.ROLE_ADD, roles=(4,)), Action(ActionType.DM_USER, payload=HELLO)],
    )

    outcome = sort_out(ItemKind.FORM.value, form.to_data(), FACTS)

    assert outcome is not None
    new = FormConfig.from_data(outcome[0])
    assert [question.label for question in new.questions] == ["Name?"] and new.title == "Apply"
    assert new.actions == [Action(ActionType.DM_USER, payload=HELLO)]


def test_what_is_stored_in_a_damaged_form_does_not_stop_the_sort_out() -> None:
    assert sort_out(ItemKind.BUTTON.value, {}, FACTS) is None
    assert sort_out(ItemKind.SELECT.value, {"options": "not a list"}, FACTS) is None
    assert sort_out(ItemKind.FORM.value, {"actions": [None, 3, {"type": "gone"}]}, FACTS) is None


def test_the_delete_action_depends_on_whether_the_bot_can_delete_the_message() -> None:
    data = _button(Action(ActionType.DELETE_MESSAGE))

    assert sort_out(ItemKind.BUTTON.value, data, FACTS, can_delete=True) is None
    assert sort_out(ItemKind.BUTTON.value, data, FACTS, can_delete=False) is not None


# ------------------------------------------------------------------ what the actions refer to


def test_everything_the_actions_refer_to_is_found_in_buttons_dropdowns_and_forms() -> None:
    button = _button(
        Action(ActionType.ROLE_ADD, roles=(1, 2)),
        Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=10),
    )
    select = SelectConfig(options=[OptionConfig("a", ItemConfig(actions=[Action(ActionType.ROLE_REMOVE, roles=(2, 3))]))])
    opener = _button(Action(ActionType.OPEN_FORM, form_id=20))
    form = FormConfig(actions=[Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=11)])

    found = references(
        [
            (ItemKind.BUTTON.value, button),
            (ItemKind.SELECT.value, select.to_data()),
            (ItemKind.BUTTON.value, opener),
            (ItemKind.FORM.value, form.to_data()),
        ]
    )

    assert found.roles == {1, 2, 3} and found.channels == {10, 11} and found.forms == {20}


def test_nothing_refers_to_anything_without_actions() -> None:
    found = references([(ItemKind.BUTTON.value, _button()), (ItemKind.FORM.value, {})])

    assert not found.roles and not found.channels and not found.forms
