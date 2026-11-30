from types import SimpleNamespace

from features.misc.builder.interactive.models import Action, ActionType
from features.misc.builder.interactive.roles import RoleProblem, plan_role_actions, referenced_role_ids, role_problem
from tests.interactive.fakes import FakeMember, FakeRole

EVERYTHING = {1, 2, 3, 4, 5}


def _action(action_type: ActionType, *roles: int) -> Action:
    return Action(action_type, roles=roles)


def test_add_only_adds_missing_roles() -> None:
    plan = plan_role_actions({1}, [_action(ActionType.ROLE_ADD, 1, 2, 3)], EVERYTHING)

    assert plan.add == (2, 3)
    assert plan.remove == ()


def test_remove_only_removes_held_roles() -> None:
    plan = plan_role_actions({1, 2}, [_action(ActionType.ROLE_REMOVE, 2, 3)], EVERYTHING)

    assert plan.add == ()
    assert plan.remove == (2,)


def test_toggle_adds_a_bundle_and_takes_all_of_it_away_again() -> None:
    toggle = [_action(ActionType.ROLE_TOGGLE, 1, 2)]

    assert plan_role_actions(set(), toggle, EVERYTHING).add == (1, 2)
    assert plan_role_actions({1}, toggle, EVERYTHING).add == (2,)  # partly held: topped up, not flipped
    assert plan_role_actions({1, 2}, toggle, EVERYTHING).remove == (1, 2)


def test_set_keeps_the_chosen_roles_and_takes_every_other_role_away() -> None:
    plan = plan_role_actions({2, 3, 99}, [_action(ActionType.ROLE_SET, 1)], EVERYTHING | {99})

    assert plan.add == (1,)
    assert set(plan.remove) == {2, 3, 99}  # nothing else stays


def test_set_leaves_a_chosen_role_the_member_already_has_alone() -> None:
    plan = plan_role_actions({1, 2, 3}, [_action(ActionType.ROLE_SET, 1, 2)], EVERYTHING)

    assert plan.add == () and plan.remove == (3,)


def test_set_to_the_roles_the_member_has_changes_nothing() -> None:
    plan = plan_role_actions({1, 2}, [_action(ActionType.ROLE_SET, 1, 2)], EVERYTHING)

    assert not plan.changes_anything


def test_actions_are_merged_into_one_net_change() -> None:
    actions = [_action(ActionType.ROLE_ADD, 2), _action(ActionType.ROLE_REMOVE, 2), _action(ActionType.ROLE_REMOVE, 1)]

    plan = plan_role_actions({1}, actions, EVERYTHING)

    assert plan.add == ()
    assert plan.remove == (1,)


def test_roles_the_bot_cannot_manage_are_skipped_and_reported() -> None:
    plan = plan_role_actions(set(), [_action(ActionType.ROLE_ADD, 1, 7)], manageable={1})

    assert plan.add == (1,)
    assert plan.skipped == (7,)


def test_set_does_not_take_away_a_role_the_bot_cannot_manage_and_does_not_report_it() -> None:
    plan = plan_role_actions({2, 3}, [_action(ActionType.ROLE_SET, 1)], manageable={1, 3})

    assert plan.add == (1,)
    assert plan.remove == (3,)  # 2 is out of the bot's reach: it stays, quietly
    assert plan.skipped == ()


def test_an_empty_plan_changes_nothing() -> None:
    plan = plan_role_actions({1}, [_action(ActionType.ROLE_ADD, 1)], EVERYTHING)

    assert not plan.changes_anything


def test_referenced_roles_are_named_once() -> None:
    actions = [_action(ActionType.ROLE_ADD, 1, 2), _action(ActionType.ROLE_SET, 2, 3)]

    assert referenced_role_ids(actions) == [1, 2, 3]


def _guild_members(
    creator_top: int, bot_top: int, *, owner: bool = False, creator_perm: bool = True
) -> tuple[FakeMember, FakeMember]:
    guild = SimpleNamespace(owner_id=1 if owner else 999)
    everyone = FakeRole(0, position=0, default=True)
    creator = FakeMember(
        id=1,
        roles=[everyone, FakeRole(50, position=creator_top)],
        permissions=("manage_roles",) if creator_perm else (),
        guild=guild,
    )
    bot = FakeMember(id=2, roles=[everyone, FakeRole(60, position=bot_top)], permissions=("manage_roles",), guild=guild)
    return creator, bot


def _problem(role: FakeRole, creator: FakeMember, bot: FakeMember) -> RoleProblem | None:
    return role_problem(role, creator, bot)  # type: ignore[arg-type]


def test_a_role_below_both_is_fine() -> None:
    creator, bot = _guild_members(creator_top=10, bot_top=10)

    assert _problem(FakeRole(5, position=5), creator, bot) is None


def test_special_roles_are_refused() -> None:
    creator, bot = _guild_members(creator_top=10, bot_top=10)

    assert _problem(FakeRole(0, position=0, default=True), creator, bot) is RoleProblem.EVERYONE
    assert _problem(FakeRole(5, position=5, managed=True), creator, bot) is RoleProblem.MANAGED


def test_a_role_at_or_above_the_creator_is_refused_unless_they_own_the_server() -> None:
    role = FakeRole(5, position=10)

    creator, bot = _guild_members(creator_top=10, bot_top=20)
    assert _problem(role, creator, bot) is RoleProblem.ABOVE_CREATOR

    owner, bot = _guild_members(creator_top=10, bot_top=20, owner=True)
    assert _problem(role, owner, bot) is None


def test_a_role_at_or_above_the_bot_is_refused_even_for_the_owner() -> None:
    owner, bot = _guild_members(creator_top=10, bot_top=10, owner=True)

    assert _problem(FakeRole(5, position=10), owner, bot) is RoleProblem.ABOVE_BOT


def test_the_creator_needs_manage_roles() -> None:
    creator, bot = _guild_members(creator_top=10, bot_top=10, creator_perm=False)

    assert _problem(FakeRole(5, position=5), creator, bot) is RoleProblem.CREATOR_MISSING_PERMISSION
