from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ui import RoleSelect, Select

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary
from features.misc.builder.interactive.editor.action_screens import (
    adding_problem,
    clash_problem,
    new_message_action,
    save_action,
)
from features.misc.builder.interactive.editor.modals import ConditionModal
from features.misc.builder.interactive.editor.ui import dependent_configs, open_condition_editor, sendable_problem
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
    FormConfig,
    ItemConfig,
    MessagePayload,
    OptionConfig,
    Question,
    SelectConfig,
    action_conflicts,
    clashing_action_roles,
    condition_conflicts,
    needless_role_changes,
    validate_config,
    validate_form_config,
    validate_select_config,
)
from tests.interactive.screen_support import (
    AnyView,
    button_item,
    children_of,
    choose_value,
    click_button,
    make_interaction,
    make_role,
    shown_view,
    view_text,
)

LANGUAGE = SupportedLanguage.ENGLISH
ADD, REMOVE, TOGGLE, SET = ActionType.ROLE_ADD, ActionType.ROLE_REMOVE, ActionType.ROLE_TOGGLE, ActionType.ROLE_SET


def _roles(action_type: ActionType, *roles: int) -> Action:
    return Action(action_type, roles=roles)


def _message(action_type: ActionType, text: str, channel_id: int | None = None) -> Action:
    return Action(action_type, payload=MessagePayload(text), channel_id=channel_id)


# ------------------------------------------------------------------ the rules


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        pytest.param([_roles(ADD, 1, 2), _roles(REMOVE, 3)], [], id="different roles"),
        pytest.param(
            [_roles(ADD, 1, 2), _roles(REMOVE, 2, 3)], [ConfigProblem.CONFLICTING_ROLE_ACTIONS], id="add and remove"
        ),
        pytest.param([_roles(ADD, 1), _roles(TOGGLE, 1)], [ConfigProblem.CONFLICTING_ROLE_ACTIONS], id="add and toggle"),
        pytest.param([_roles(TOGGLE, 1), _roles(TOGGLE, 1)], [ConfigProblem.CONFLICTING_ROLE_ACTIONS], id="toggle twice"),
        pytest.param([_roles(ADD, 1), _roles(ADD, 1)], [ConfigProblem.CONFLICTING_ROLE_ACTIONS], id="the same twice"),
        pytest.param([_roles(SET, 1), _roles(ADD, 2)], [ConfigProblem.SET_NOT_ALONE], id="set and add"),
        pytest.param([_roles(SET, 1), _roles(REMOVE, 2)], [ConfigProblem.SET_NOT_ALONE], id="set and remove"),
        pytest.param([_roles(SET, 1), _roles(SET, 2)], [ConfigProblem.SET_NOT_ALONE], id="set twice"),
        pytest.param(
            [_roles(SET, 1), _roles(REMOVE, 1)],
            [ConfigProblem.SET_NOT_ALONE, ConfigProblem.CONFLICTING_ROLE_ACTIONS],
            id="set and the same role",
        ),
        pytest.param(
            [_roles(SET, 1), _message(ActionType.REPLY, "hi"), Action(ActionType.DELETE_MESSAGE)],
            [],
            id="set next to messages",
        ),
        pytest.param([_roles(ADD, 1), _roles(REMOVE, 2), _roles(TOGGLE, 3)], [], id="three of a kind"),
        pytest.param(
            [_message(ActionType.REPLY, "a"), _message(ActionType.REPLY, "b")],
            [ConfigProblem.TOO_MANY_RESPONDING_ACTIONS],
            id="two replies",
        ),
        pytest.param(
            [_message(ActionType.DM_USER, "hi"), _message(ActionType.DM_USER, "hi")],
            [ConfigProblem.DUPLICATE_ACTION],
            id="same dm",
        ),
        pytest.param([_message(ActionType.DM_USER, "hi"), _message(ActionType.DM_USER, "bye")], [], id="other dm"),
        pytest.param(
            [_message(ActionType.SEND_CHANNEL, "hi", 7), _message(ActionType.SEND_CHANNEL, "hi", 8)], [], id="other channel"
        ),
        pytest.param(
            [_message(ActionType.SEND_CHANNEL, "hi", 7), _message(ActionType.SEND_CHANNEL, "hi", 7)],
            [ConfigProblem.DUPLICATE_ACTION],
            id="same channel message",
        ),
        pytest.param([Action(ActionType.DELETE_MESSAGE)] * 2, [ConfigProblem.DUPLICATE_ACTION], id="delete twice"),
        pytest.param([_roles(ADD), _roles(ADD)], [], id="unfinished actions are not blamed"),
    ],
)
def test_the_ways_actions_contradict_or_repeat_each_other(actions: list[Action], expected: list[ConfigProblem]) -> None:
    assert action_conflicts(actions) == expected


def test_the_roles_two_actions_share_are_named_once_in_order() -> None:
    actions = [_roles(ADD, 1, 2, 3), _roles(REMOVE, 3, 2), _roles(TOGGLE, 3, 9)]

    assert clashing_action_roles(actions) == [2, 3]
    assert clashing_action_roles([_roles(ADD, 1), _message(ActionType.REPLY, "hi")]) == []


def test_every_check_of_a_configuration_knows_the_rules() -> None:
    clashing = [_roles(ADD, 1), _roles(REMOVE, 1)]

    assert validate_config(ItemConfig(actions=clashing)) == [ConfigProblem.CONFLICTING_ROLE_ACTIONS]
    assert ConfigProblem.CONFLICTING_ROLE_ACTIONS in validate_form_config(
        FormConfig(title="Apply", questions=[Question("Name?")], actions=clashing)
    )
    option = OptionConfig("o1", ItemConfig(actions=[_roles(SET, 1), _roles(ADD, 2)]))
    assert validate_select_config(SelectConfig(options=[option])) == [ConfigProblem.SET_NOT_ALONE]


# ------------------------------------------------------------------ checking one action against the others


def test_a_new_action_is_checked_against_the_actions_of_the_item() -> None:
    config = ItemConfig(actions=[_roles(REMOVE, 2), _message(ActionType.REPLY, "hi")])

    taken = clash_problem(LANGUAGE, config, None, _roles(ADD, 2, 3))
    set_role = clash_problem(LANGUAGE, config, None, _roles(SET, 5))
    second_reply = clash_problem(LANGUAGE, config, None, _message(ActionType.REPLY, "again"))

    assert taken is not None and "Role Used Twice" in taken and "<@&2>" in taken and "<@&3>" not in taken
    assert set_role is not None and "Set Role Alone" in set_role
    assert second_reply is not None and "Too Many Replies" in second_reply
    assert clash_problem(LANGUAGE, config, None, _roles(ADD, 3)) is None
    assert clash_problem(LANGUAGE, config, None, _message(ActionType.DM_USER, "hi")) is None


def test_an_action_does_not_clash_with_its_own_old_version() -> None:
    config = ItemConfig(actions=[_roles(ADD, 1, 2), _roles(REMOVE, 3)])

    assert clash_problem(LANGUAGE, config, 0, _roles(TOGGLE, 1, 2)) is None  # the same action, turned into another type
    assert clash_problem(LANGUAGE, config, 0, _roles(ADD, 3)) is not None  # but not onto the roles of the other one


def test_what_the_other_actions_got_wrong_among_themselves_is_not_blamed_on_this_one() -> None:
    config = ItemConfig(actions=[_roles(ADD, 1), _roles(REMOVE, 1)])  # old data

    assert clash_problem(LANGUAGE, config, None, _roles(ADD, 5)) is None


def test_adding_roles_is_refused_while_the_item_sets_the_role() -> None:
    sets = ItemConfig(actions=[_roles(SET, 1)])

    assert "Set Role Alone" in (adding_problem(LANGUAGE, sets, "roles") or "")
    assert adding_problem(LANGUAGE, sets, "message") is None  # messages go with it
    assert adding_problem(LANGUAGE, sets) is None
    assert adding_problem(LANGUAGE, ItemConfig(actions=[_roles(ADD, 1)]), "roles") is None


def test_a_new_message_screen_starts_with_a_reply_unless_the_item_replies_already() -> None:
    assert new_message_action(LANGUAGE, ItemConfig()).type is ActionType.REPLY
    assert new_message_action(LANGUAGE, ItemConfig(actions=[_message(ActionType.DM_USER, "hi")])).type is ActionType.REPLY
    assert new_message_action(LANGUAGE, ItemConfig(actions=[_message(ActionType.REPLY, "hi")])).type is ActionType.DM_USER


def test_saving_names_the_roles_that_are_used_twice_and_stores_nothing() -> None:
    config = ItemConfig(actions=[_roles(REMOVE, 2, 4)])

    problem = save_action(LANGUAGE, config, [], None, _roles(ADD, 2, 3, 4), in_form=False)

    assert problem is not None and "<@&2>, <@&4>" in problem and "<@&3>" not in problem
    assert config.actions == [_roles(REMOVE, 2, 4)]


# ------------------------------------------------------------------ the screens


def _type_of(view: AnyView) -> str:
    """The type the type dropdown of an action screen shows as chosen."""
    return next(option.value for option in children_of(view, Select)[0].options if option.default)


async def test_picking_a_role_another_action_uses_is_refused_at_once(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens, _roles(REMOVE, 2))
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await choose_value(children_of(view, RoleSelect)[0], make_role(2), make_role(3))

    shown = shown_view(interaction)
    assert isinstance(shown, screens.views.RoleActionView)
    assert "Role Used Twice" in view_text(shown) and "<@&2>" in view_text(shown)
    assert children_of(shown, RoleSelect)[0].default_values == []  # the pick was not taken over
    assert button.config.actions == [_roles(REMOVE, 2)]


async def test_a_role_that_is_free_is_taken_over(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens, _roles(REMOVE, 2))
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await choose_value(children_of(view, RoleSelect)[0], make_role(3))

    assert [value.id for value in children_of(shown_view(interaction), RoleSelect)[0].default_values] == [3]


async def test_the_type_cannot_become_set_role_next_to_other_role_actions(screens: SimpleNamespace) -> None:
    button = button_item(screens, _roles(REMOVE, 2))
    view = screens.views.RoleActionView(screens.session, button.id, action=_roles(ADD, 5))

    interaction = await choose_value(children_of(view, Select)[0], "role_set")

    shown = shown_view(interaction)
    assert "Set Role Alone" in view_text(shown) and _type_of(shown) == "role_add"  # still what it was
    assert (
        _type_of(shown_view(await choose_value(children_of(view, Select)[0], "role_toggle"))) == "role_toggle"
    )  # others work


async def test_set_role_can_be_chosen_when_it_is_the_only_role_action(screens: SimpleNamespace) -> None:
    button = button_item(screens, _message(ActionType.REPLY, "hi"))
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await choose_value(children_of(view, Select)[0], "role_set")

    assert _type_of(shown_view(interaction)) == "role_set" and "Set Role Alone" not in view_text(shown_view(interaction))


async def test_the_type_cannot_become_a_second_reply(screens: SimpleNamespace) -> None:
    button = button_item(screens, _message(ActionType.REPLY, "hi"))
    view = screens.views.MessageActionView(screens.session, button.id, action=_message(ActionType.DM_USER, "yo"))

    interaction = await choose_value(children_of(view, Select)[0], "reply")

    shown = shown_view(interaction)
    assert "Too Many Replies" in view_text(shown) and _type_of(shown) == "dm_user"


async def test_a_new_message_screen_does_not_start_with_a_second_reply(screens: SimpleNamespace) -> None:
    button = button_item(screens, _message(ActionType.REPLY, "hi"))

    view = screens.views.MessageActionView(screens.session, button.id)

    assert _type_of(view) == "dm_user"


async def test_adding_roles_to_an_item_that_sets_the_role_is_refused_on_the_list(screens: SimpleNamespace) -> None:
    button = button_item(screens, _roles(SET, 1))
    view = screens.views.ItemActionsView(screens.session, button.id)
    (dropdown,) = [s for s in children_of(view, Select) if "Add an action" in (s.placeholder or "")]

    refused = await choose_value(dropdown, "roles")
    allowed_message = await choose_value(dropdown, "message")

    assert isinstance(shown_view(refused), screens.views.ItemActionsView) and "Set Role Alone" in view_text(
        shown_view(refused)
    )
    assert isinstance(shown_view(allowed_message), screens.views.MessageActionView)


async def test_saving_never_stores_actions_that_contradict_each_other(screens: SimpleNamespace) -> None:
    button = button_item(screens, _roles(ADD, 1))
    clashing = screens.views.RoleActionView(screens.session, button.id, action=_roles(REMOVE, 1))

    interaction = await click_button(clashing, "Save")

    assert "Role Used Twice" in view_text(shown_view(interaction)) and "<@&1>" in view_text(shown_view(interaction))
    assert button.config.actions == [_roles(ADD, 1)]


async def test_editing_an_action_keeps_its_own_roles_selectable(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens, _roles(ADD, 1, 2), _roles(REMOVE, 3))
    view = screens.views.RoleActionView(screens.session, button.id, index=0)

    toggled = await choose_value(children_of(view, Select)[0], "role_toggle")
    saved = await click_button(shown_view(toggled), "Save")

    assert button.config.actions[0] == _roles(TOGGLE, 1, 2)
    assert isinstance(shown_view(saved), screens.views.ItemActionsView)


# ------------------------------------------------------------------ sending


def _library_with_button(*actions: Action) -> tuple[InteractiveLibrary, object]:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.actions.extend(actions)
    return library, button


def test_a_message_with_contradicting_actions_cannot_be_sent() -> None:
    library, button = _library_with_button(_roles(ADD, 1), _roles(REMOVE, 1))

    problem = sendable_problem(LANGUAGE, [button], library)  # type: ignore[list-item]

    assert problem is not None and "Conflicting Actions" in problem and "Gamer" in problem


def test_actions_that_fit_together_can_be_sent() -> None:
    library, button = _library_with_button(_roles(ADD, 1), _roles(REMOVE, 2), _message(ActionType.REPLY, "hi"))

    assert sendable_problem(LANGUAGE, [button], library) is None  # type: ignore[list-item]


def test_contradicting_actions_of_an_option_or_of_a_form_cannot_be_sent() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, placeholder="Pick")
    option = select.add_option("One")
    option.config.actions.extend([_roles(SET, 1), _roles(ADD, 2)])
    assert "Conflicting Actions" in (sendable_problem(LANGUAGE, [select], library) or "")

    option.config.actions[:] = [_roles(ADD, 2)]
    assert sendable_problem(LANGUAGE, [select], library) is None

    form = library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])
    form.config.actions.extend([_message(ActionType.DM_USER, "hi"), _message(ActionType.DM_USER, "hi")])
    opener = library.new_draft(DraftKind.BUTTON, label="Apply")
    opener.config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))
    assert "Conflicting Actions" in (sendable_problem(LANGUAGE, [opener], library) or "")


# ------------------------------------------------------------------ the conditions an item runs under


def _required(*roles: int, match_all: bool = False) -> Condition:
    return Condition(ConditionType.ROLE_REQUIRED, roles=roles, match_all=match_all)


def _forbidden(*roles: int) -> Condition:
    return Condition(ConditionType.ROLE_FORBIDDEN, roles=roles)


ADDS, REMOVES = ConfigProblem.ADDS_REQUIRED_ROLE, ConfigProblem.REMOVES_FORBIDDEN_ROLE


@pytest.mark.parametrize(
    ("actions", "conditions", "expected"),
    [
        pytest.param([_roles(ADD, 1, 3)], [_required(1)], {ADDS: [1]}, id="adds the required role"),
        pytest.param([_roles(ADD, 1)], [_required(1, 2)], {}, id="any of two may be held instead"),
        pytest.param([_roles(ADD, 1)], [_required(1, 2, match_all=True)], {ADDS: [1]}, id="all of them are held"),
        pytest.param([_roles(REMOVE, 4, 5)], [_forbidden(4)], {REMOVES: [4]}, id="removes the blocked role"),
        pytest.param([_roles(REMOVE, 4)], [_forbidden(4, 6)], {REMOVES: [4]}, id="blocked together with others"),
        pytest.param([_roles(ADD, 4)], [_forbidden(4)], {}, id="joining is what a block is for"),
        pytest.param([_roles(REMOVE, 1)], [_required(1)], {}, id="leaving is what a requirement is for"),
        pytest.param([_roles(TOGGLE, 1)], [_required(1)], {}, id="toggling still changes something"),
        pytest.param([_roles(TOGGLE, 4)], [_forbidden(4)], {}, id="toggling a blocked role too"),
        pytest.param([_roles(SET, 1)], [_required(1)], {}, id="set role takes the others away"),
        pytest.param(
            [_roles(ADD, 1, 2), _roles(REMOVE, 4, 7)],
            [_required(1), _forbidden(2, 4)],
            {ADDS: [1], REMOVES: [4]},
            id="both at once",
        ),
        pytest.param(
            [_message(ActionType.REPLY, "hi")],
            [_required(1), _forbidden(2), Condition(ConditionType.COOLDOWN, amount=5)],
            {},
            id="no roles",
        ),
    ],
)
def test_the_conditions_can_make_a_role_change_pointless(
    actions: list[Action], conditions: list[Condition], expected: dict[ConfigProblem, list[int]]
) -> None:
    assert needless_role_changes(actions, conditions) == expected
    assert condition_conflicts(actions, conditions) == list(expected)


def test_every_check_of_a_configuration_knows_the_conditions() -> None:
    adding = ItemConfig(actions=[_roles(ADD, 1)], conditions=[_required(1)])
    assert validate_config(adding) == [ADDS]

    # An option runs under the conditions of its dropdown as well.
    option = ItemConfig(actions=[_roles(REMOVE, 2)])
    assert validate_config(option, inherited=[_forbidden(2)]) == [REMOVES]
    assert validate_config(option) == []

    select = SelectConfig(conditions=[_required(1)], options=[OptionConfig("o1", ItemConfig(actions=[_roles(ADD, 1)]))])
    assert validate_select_config(select) == [ADDS]
    form = FormConfig(title="Apply", questions=[Question("Name?")], actions=[_roles(ADD, 1)], conditions=[_required(1)])
    assert ADDS in validate_form_config(form)


def test_a_new_action_is_checked_against_the_conditions_too() -> None:
    config = ItemConfig(conditions=[_required(1)])

    held = clash_problem(LANGUAGE, config, None, _roles(ADD, 1, 3))
    assert held is not None and "Role Already Held" in held and "<@&1>" in held and "<@&3>" not in held
    assert clash_problem(LANGUAGE, config, None, _roles(ADD, 3)) is None
    assert clash_problem(LANGUAGE, config, None, _roles(REMOVE, 1)) is None

    inherited = [_forbidden(2)]  # the conditions of the dropdown the option belongs to
    blocked = clash_problem(LANGUAGE, ItemConfig(), None, _roles(REMOVE, 2), inherited)
    assert blocked is not None and "Role Blocked" in blocked and "<@&2>" in blocked
    assert clash_problem(LANGUAGE, ItemConfig(), None, _roles(REMOVE, 2)) is None  # not without the dropdown block


def test_a_role_change_the_conditions_made_pointless_before_is_not_blamed_on_a_new_action() -> None:
    config = ItemConfig(actions=[_roles(ADD, 1)], conditions=[_required(1)])  # old data

    assert clash_problem(LANGUAGE, config, None, _roles(ADD, 5)) is None


def test_saving_names_the_roles_that_the_conditions_make_pointless_and_stores_nothing() -> None:
    config = ItemConfig(conditions=[_forbidden(4, 5)])

    problem = save_action(LANGUAGE, config, [], None, _roles(REMOVE, 4, 6), in_form=False)

    assert problem is not None and "Role Blocked" in problem and "<@&4>" in problem and "<@&6>" not in problem
    assert config.actions == []
    inherited = [_required(9)]
    problem = save_action(LANGUAGE, ItemConfig(), inherited, None, _roles(ADD, 9), in_form=False)
    assert problem is not None and "Role Already Held" in problem


async def test_picking_the_role_the_item_requires_is_refused_at_once(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens)
    button.config.conditions.append(_required(5))
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await choose_value(children_of(view, RoleSelect)[0], make_role(5), make_role(6))

    shown = shown_view(interaction)
    assert "Role Already Held" in view_text(shown) and "<@&5>" in view_text(shown)
    assert children_of(shown, RoleSelect)[0].default_values == []  # the pick was not taken over


async def test_the_type_cannot_become_remove_for_a_blocked_role(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    button.config.conditions.append(_forbidden(4))
    view = screens.views.RoleActionView(screens.session, button.id, action=_roles(ADD, 4))

    interaction = await choose_value(children_of(view, Select)[0], "role_remove")

    shown = shown_view(interaction)
    assert "Role Blocked" in view_text(shown) and _type_of(shown) == "role_add"
    assert _type_of(shown_view(await choose_value(children_of(view, Select)[0], "role_toggle"))) == "role_toggle"


async def test_an_option_is_checked_against_the_conditions_of_its_dropdown(screens: SimpleNamespace, allowed: None) -> None:
    select = screens.session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    option = select.add_option("One")
    select.config.conditions.append(_required(5))
    view = screens.views.RoleActionView(screens.session, select.id, option_key=option.key)

    interaction = await choose_value(children_of(view, RoleSelect)[0], make_role(5))

    assert "Role Already Held" in view_text(shown_view(interaction))


async def test_saving_never_stores_an_action_the_conditions_make_pointless(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    button.config.conditions.append(_required(1))
    pointless = screens.views.RoleActionView(screens.session, button.id, action=_roles(ADD, 1))

    interaction = await click_button(pointless, "Save")

    assert "Role Already Held" in view_text(shown_view(interaction)) and button.config.actions == []


def _condition_modal(config: ItemConfig, condition: Condition, **keywords: object) -> tuple[ConditionModal, AsyncMock]:
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, config, None, condition.type, None, after, **keywords)  # type: ignore[arg-type]
    modal.roles_input = SimpleNamespace(values=[make_role(role) for role in condition.roles])  # type: ignore[assignment]
    modal.match_input = SimpleNamespace(value="all" if condition.match_all else "any")  # type: ignore[assignment]
    return modal, after


async def test_a_condition_that_makes_an_existing_action_pointless_is_refused() -> None:
    config = ItemConfig(actions=[_roles(ADD, 1, 2), _roles(REMOVE, 3)])

    modal, after = _condition_modal(config, _required(1))
    await modal.on_submit(make_interaction())
    assert (
        config.conditions == []
        and "Role Already Held" in after.await_args_list[-1].args[1]
        and "<@&1>" in after.await_args_list[-1].args[1]
    )

    modal, after = _condition_modal(config, _forbidden(3))
    await modal.on_submit(make_interaction())
    assert config.conditions == [] and "Role Blocked" in after.await_args_list[-1].args[1]

    modal, after = _condition_modal(config, _required(7))
    await modal.on_submit(make_interaction())
    assert config.conditions == [_required(7)] and after.await_args_list[-1].args[1] is None


async def test_a_condition_of_a_dropdown_is_checked_against_the_actions_of_its_options() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, placeholder="Pick")
    first, second = select.add_option("One"), select.add_option("Two")
    second.config.actions.append(_roles(ADD, 8))
    second.config.conditions.append(_forbidden(4))
    below = dependent_configs(select, None)
    assert below == [first.config, second.config]

    modal, after = _condition_modal(select.config, _required(8), dependents=below)
    await modal.on_submit(make_interaction())
    assert select.config.conditions == [] and "Role Already Held" in after.await_args_list[-1].args[1]

    second.config.actions.append(_roles(REMOVE, 4))  # the option blocks 4 itself, so removing it is pointless
    modal, after = _condition_modal(select.config, _required(1), dependents=below)
    await modal.on_submit(make_interaction())
    assert select.config.conditions == [] and "Role Blocked" in after.await_args_list[-1].args[1]

    second.config.actions.pop()
    second.config.actions.pop()
    modal, after = _condition_modal(select.config, _required(1), dependents=below)
    await modal.on_submit(make_interaction())
    assert select.config.conditions == [_required(1)] and after.await_args_list[-1].args[1] is None


def test_only_the_dropdown_itself_hands_its_options_over() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, placeholder="Pick")
    option = select.add_option("One")
    button = library.new_draft(DraftKind.BUTTON, label="x")

    assert dependent_configs(select, None) == [option.config]
    assert dependent_configs(select, option.key) == []  # the conditions of an option are its own
    assert dependent_configs(button, None) == []


async def test_the_conditions_screen_of_a_dropdown_hands_the_options_to_the_modal(screens: SimpleNamespace) -> None:
    select = screens.session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    option = select.add_option("One")
    view = screens.views.ItemConditionsView(screens.session, select.id)
    (dropdown,) = [s for s in children_of(view, Select) if any(o.value == "role_required" for o in s.options)]

    interaction = await choose_value(dropdown, "role_required")

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ConditionModal) and list(modal.dependents) == [option.config]


async def test_opening_the_condition_editor_passes_the_options_on() -> None:
    below = [ItemConfig(actions=[_roles(ADD, 1)])]
    interaction = make_interaction()

    await open_condition_editor(
        interaction, LANGUAGE, ItemConfig(), [], ConditionType.ROLE_REQUIRED, None, AsyncMock(), below=below
    )

    assert interaction.response.send_modal.await_args_list[-1].args[0].dependents == below


def test_a_dropdown_whose_conditions_make_an_option_pointless_cannot_be_sent() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, placeholder="Pick")
    option = select.add_option("One")
    option.config.actions.append(_roles(ADD, 1))
    assert sendable_problem(LANGUAGE, [select], library) is None

    select.config.conditions.append(_required(1))
    problem = sendable_problem(LANGUAGE, [select], library)
    assert problem is not None and "Conflicting Actions" in problem

    select.config.conditions[:] = [_forbidden(2)]
    option.config.actions[:] = [_roles(REMOVE, 2)]
    assert "Conflicting Actions" in (sendable_problem(LANGUAGE, [select], library) or "")


def test_a_button_whose_own_condition_makes_its_action_pointless_cannot_be_sent() -> None:
    library, button = _library_with_button(_roles(ADD, 1))
    button.config.conditions.append(_required(1))  # type: ignore[attr-defined]

    assert "Conflicting Actions" in (sendable_problem(LANGUAGE, [button], library) or "")  # type: ignore[list-item]
