from datetime import UTC, datetime, timedelta

from features.misc.builder.interactive.conditions import ConditionFailure, CooldownTracker, check_conditions
from features.misc.builder.interactive.models import Condition, ConditionType
from tests.interactive.fakes import FakeMember, FakeRole

NOW = datetime(2026, 11, 9, tzinfo=UTC)
GAMER, MUTED = FakeRole(10), FakeRole(20)


def _check(member: FakeMember, *conditions: Condition) -> ConditionFailure | None:
    return check_conditions(member, conditions, now=NOW)  # type: ignore[arg-type]


def test_any_required_role_is_enough_by_default() -> None:
    condition = Condition(ConditionType.ROLE_REQUIRED, roles=(10, 11))

    assert _check(FakeMember(roles=[GAMER]), condition) is None
    assert _check(FakeMember(roles=[MUTED]), condition) is not None


def test_all_required_roles_are_needed_when_asked_for() -> None:
    condition = Condition(ConditionType.ROLE_REQUIRED, roles=(10, 20), match_all=True)

    assert _check(FakeMember(roles=[GAMER]), condition) is not None
    assert _check(FakeMember(roles=[GAMER, MUTED]), condition) is None


def test_a_forbidden_role_blocks() -> None:
    condition = Condition(ConditionType.ROLE_FORBIDDEN, roles=(20,))

    assert _check(FakeMember(roles=[GAMER]), condition) is None
    failure = _check(FakeMember(roles=[GAMER, MUTED]), condition)
    assert failure is not None and failure.condition is condition


def test_any_one_of_the_permissions_is_enough() -> None:
    condition = Condition(ConditionType.PERMISSIONS, permissions=("kick_members", "manage_messages"))

    assert _check(FakeMember(permissions=("manage_messages",)), condition) is None
    assert _check(FakeMember(permissions=("send_messages",)), condition) is not None


def test_account_age_counts_whole_days() -> None:
    condition = Condition(ConditionType.ACCOUNT_AGE, amount=30)

    assert _check(FakeMember(created_at=NOW - timedelta(days=30)), condition) is None
    assert _check(FakeMember(created_at=NOW - timedelta(days=29, hours=23)), condition) is not None


def test_member_age_needs_a_known_join_date() -> None:
    condition = Condition(ConditionType.MEMBER_AGE, amount=7)

    assert _check(FakeMember(joined_at=NOW - timedelta(days=8)), condition) is None
    assert _check(FakeMember(joined_at=NOW - timedelta(days=1)), condition) is not None
    assert _check(FakeMember(joined_at=None), condition) is not None


def test_the_first_unmet_condition_is_reported() -> None:
    first = Condition(ConditionType.ROLE_REQUIRED, roles=(10,))
    second = Condition(ConditionType.ROLE_FORBIDDEN, roles=(20,))

    failure = _check(FakeMember(roles=[MUTED]), first, second)

    assert failure is not None and failure.condition is first


def test_stateful_conditions_are_left_to_the_caller() -> None:
    conditions = (Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5))

    assert _check(FakeMember(), *conditions) is None


def test_cooldown_expires() -> None:
    now = [100.0]
    tracker = CooldownTracker(clock=lambda: now[0])
    key = (1, "", 42)

    assert tracker.remaining(key) == 0
    tracker.start(key, 5)
    assert tracker.remaining(key) == 5
    now[0] += 2.5
    assert tracker.remaining(key) == 3
    now[0] += 3
    assert tracker.remaining(key) == 0


def test_cooldowns_are_independent_per_user_and_item() -> None:
    tracker = CooldownTracker(clock=lambda: 0.0)
    tracker.start((1, "", 42), 5)

    assert tracker.remaining((1, "", 43)) == 0
    assert tracker.remaining((2, "", 42)) == 0
