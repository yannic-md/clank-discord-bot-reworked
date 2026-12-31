from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from core.db.repositories.global_chat.user_repository import UserSettings, UserToggle
from features.global_chat.common.nicknames import NicknameProblem
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.message_flow.model import ChatAuthor

NOW = datetime(2026, 12, 7, 12, 0, 0)


class Clock:
    def __init__(self) -> None:
        self.now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def preferences(clock: Clock) -> UserPreferences:
    return UserPreferences(clock=clock)


async def test_what_the_database_knows_is_remembered(preferences: UserPreferences, settings_db: SimpleNamespace) -> None:
    anna = UserSettings(1, nickname="Anna", profile_link=False)
    settings_db.list_user_settings.return_value = [anna, UserSettings(2, mention_dm=False)]

    await preferences.load()

    assert preferences.of(1) == anna and not preferences.wants_mention_dm(2)
    assert preferences.of(3) == UserSettings(3)  # (nothing stored: the defaults)
    assert preferences.wants_status_avatar(3) and preferences.wants_mention_dm(3)
    assert await preferences.set_nickname(3, "anna") is NicknameProblem.TAKEN


async def test_a_nickname_is_stored_and_the_next_one_has_to_wait(
    preferences: UserPreferences, clock: Clock, settings_db: SimpleNamespace
) -> None:
    assert preferences.next_nickname_change(1) is None

    assert await preferences.set_nickname(1, "  Anna  ") is None

    settings_db.set_user_nickname.assert_awaited_once_with(1, "Anna", "anna", NOW)
    assert preferences.of(1) == UserSettings(1, nickname="Anna", nickname_changed_at=NOW)
    assert preferences.next_nickname_change(1) == NOW + timedelta(days=7)
    assert await preferences.set_nickname(1, "Berta") is NicknameProblem.WAIT
    assert await preferences.set_nickname(1, "Anna") is None  # (nothing changes: nothing to wait for)

    clock.now = NOW + timedelta(days=7)
    assert preferences.next_nickname_change(1) is None
    assert await preferences.set_nickname(1, "Berta") is None
    assert preferences.of(1).nickname == "Berta" and settings_db.set_user_nickname.await_count == 2


async def test_a_nickname_is_free_again_once_it_is_given_up(
    preferences: UserPreferences, clock: Clock, settings_db: SimpleNamespace
) -> None:
    await preferences.set_nickname(1, "Anna")
    assert await preferences.set_nickname(2, "ANNA") is NicknameProblem.TAKEN

    clock.now = NOW + timedelta(days=8)
    await preferences.set_nickname(1, "Berta")

    assert await preferences.set_nickname(2, "Anna") is None
    assert settings_db.set_user_nickname.await_count == 3


async def test_a_name_the_database_knows_already_is_taken(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    settings_db.set_user_nickname.return_value = False

    assert await preferences.set_nickname(1, "Anna") is NicknameProblem.TAKEN
    assert preferences.of(1) == UserSettings(1)


async def test_the_rules_and_the_checks_can_turn_a_name_down(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    preferences.nickname_checks.append(lambda name: "bad" not in name.lower())

    assert await preferences.set_nickname(1, "Admin") is NicknameProblem.RESERVED
    assert await preferences.set_nickname(1, "Very Bad") is NicknameProblem.BLOCKED
    settings_db.set_user_nickname.assert_not_awaited()
    assert await preferences.set_nickname(1, "Good") is None


async def test_ranks_can_shorten_the_wait(preferences: UserPreferences, settings_db: SimpleNamespace) -> None:
    preferences.nickname_wait = lambda user_id: timedelta(days=1 if user_id == 1 else 7)
    await preferences.set_nickname(1, "Anna")
    await preferences.set_nickname(2, "Berta")

    assert preferences.next_nickname_change(1) == NOW + timedelta(days=1)
    assert preferences.next_nickname_change(2) == NOW + timedelta(days=7)
    assert settings_db.set_user_nickname.await_count == 2


async def test_a_nickname_the_team_locked_stays(preferences: UserPreferences, settings_db: SimpleNamespace) -> None:
    preferences.settings[1] = UserSettings(1, nickname="Set by the team", nickname_locked=True)

    assert await preferences.set_nickname(1, "Anna") is NicknameProblem.LOCKED
    assert await preferences.reset_nickname(1) is NicknameProblem.LOCKED

    settings_db.set_user_nickname.assert_not_awaited()
    settings_db.reset_user_nickname.assert_not_awaited()


async def test_resetting_takes_the_name_away_and_keeps_the_wait(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    assert await preferences.reset_nickname(1) is None  # (there is none)
    settings_db.reset_user_nickname.assert_not_awaited()
    await preferences.set_nickname(1, "Anna")

    assert await preferences.reset_nickname(1) is None

    settings_db.reset_user_nickname.assert_awaited_once_with(1)
    assert preferences.of(1) == UserSettings(1, nickname_changed_at=NOW)
    assert await preferences.set_nickname(1, "Berta") is NicknameProblem.WAIT
    assert await preferences.set_nickname(2, "Anna") is None


@pytest.mark.parametrize("toggle", list(UserToggle))
async def test_a_setting_is_switched_off_and_on(
    preferences: UserPreferences, settings_db: SimpleNamespace, toggle: UserToggle
) -> None:
    await preferences.set_toggle(1, toggle, False)

    settings_db.set_user_toggle.assert_awaited_once_with(1, toggle, False)
    expected = replace(
        UserSettings(1),
        profile_link=toggle is not UserToggle.PROFILE_LINK,
        status_avatar=toggle is not UserToggle.STATUS_AVATAR,
        mention_dm=toggle is not UserToggle.MENTION_DM,
    )
    assert preferences.of(1) == expected

    await preferences.set_toggle(1, toggle, True)
    assert preferences.of(1) == UserSettings(1)


async def test_the_card_colour_is_kept_and_can_be_taken_back(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    await preferences.set_card_colour(1, 0x5865F2)

    settings_db.set_user_card_colour.assert_awaited_once_with(1, 0x5865F2)
    assert preferences.of(1) == UserSettings(1, card_colour=0x5865F2)

    await preferences.set_card_colour(1, None)
    assert preferences.of(1) == UserSettings(1)


async def test_the_message_colour_is_kept_and_goes_with_the_author(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    await preferences.set_message_colour(1, 0x5865F2)

    settings_db.set_user_message_colour.assert_awaited_once_with(1, 0x5865F2)
    assert preferences.of(1) == UserSettings(1, message_colour=0x5865F2)
    assert preferences.as_shown(ChatAuthor(1, "Alice", None, "alice_01")).colour == 0x5865F2

    await preferences.set_message_colour(1, None)
    assert preferences.of(1) == UserSettings(1)


def test_an_author_is_shown_with_their_nickname_and_their_choice_about_the_link(preferences: UserPreferences) -> None:
    author = ChatAuthor(1, "Alice", None, "alice_01")
    assert preferences.as_shown(author) == author

    preferences.settings[1] = UserSettings(1, nickname="Nick", profile_link=False)
    shown = preferences.as_shown(author)

    assert shown == ChatAuthor(1, "Nick", None, "alice_01", nicknamed=True, profile_link=False)
    unknown = preferences.as_shown(ChatAuthor(1, "?", None))
    assert unknown.username == "?"  # (the line "sent by" never says the nickname)


def test_only_the_nicknames_of_those_who_have_one_are_given(preferences: UserPreferences) -> None:
    preferences.settings[1] = UserSettings(1, nickname="Nick")
    preferences.settings[2] = UserSettings(2, profile_link=False)

    assert preferences.nicknames([1, 2, 3]) == {1: "Nick"}


async def test_a_rank_gets_a_name_and_loses_it_again(preferences: UserPreferences, settings_db: SimpleNamespace) -> None:
    assert await preferences.set_rank_name(1, "  Kaffee   König ") is None
    settings_db.set_user_rank_name.assert_awaited_once_with(1, "Kaffee König")
    assert preferences.of(1) == UserSettings(1, rank_name="Kaffee König")
    assert preferences.as_shown(ChatAuthor(1, "Alice", None)).rank_name == "Kaffee König"

    assert await preferences.set_rank_name(1, "   ") is None
    settings_db.set_user_rank_name.assert_awaited_with(1, None)
    assert preferences.of(1).rank_name is None


async def test_the_rules_and_the_checks_can_turn_the_name_of_a_rank_down(
    preferences: UserPreferences, settings_db: SimpleNamespace
) -> None:
    preferences.nickname_checks.append(lambda name: "bad" not in name.lower())

    assert await preferences.set_rank_name(1, "Mythos") is NicknameProblem.RESERVED
    assert await preferences.set_rank_name(1, "Very Bad") is NicknameProblem.BLOCKED
    settings_db.set_user_rank_name.assert_not_awaited()
    assert preferences.of(1).rank_name is None
