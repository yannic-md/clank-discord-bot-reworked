import asyncio
import logging
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from core.db.repositories.global_chat.experience_repository import GuildDayDelta, UserDayDelta, UserDelta, UserStatsRecord
from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus, MessageType
from features.global_chat.config import MAX_LEVEL
from features.global_chat.levels import experience as experience_module
from features.global_chat.levels.curve import level_for, progress_of, total_xp_for, xp_for_next_level
from features.global_chat.levels.experience import ExperienceService, UserStats, is_worth_experience
from features.global_chat.levels.ranks import next_rank_level
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock, settle

NOW = datetime(2026, 12, 7, 23, 59, 0)
DAY = date(2026, 12, 7)


def _record(**fields: Any) -> MessageRecord:
    record = MessageRecord(10, MessageType.USER, 5, 1, 2, 3, "hello", None, None, MessageStatus.PENDING, NOW, xp=20)
    return replace(record, **fields)


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(experience_module, "add_experience", mock)
    return mock


#
#                                       CURVE AND RANKS (their levels)
#


@pytest.mark.parametrize(
    ("level", "to_next", "total"),
    [  # the table of the issue (#32), row by row
        (1, 106, 0),
        (5, 135, 466),
        (10, 180, 1_227),
        (25, 375, 5_180),
        (50, 900, 20_335),
        (100, 2_700, 105_270),
        (160, 6_180, 362_732),
        (200, 9_300, 668_640),
    ],
)
def test_the_curve_is_the_one_of_the_table(level: int, to_next: int, total: int) -> None:
    assert (xp_for_next_level(level), total_xp_for(level)) == (to_next, total)


def test_every_level_begins_exactly_at_its_experience() -> None:
    assert total_xp_for(MAX_LEVEL) == 1_247_075  # the last row of the table
    for level in range(2, MAX_LEVEL + 1):
        start: int = total_xp_for(level)
        assert start == total_xp_for(level - 1) + xp_for_next_level(level - 1)
        assert (level_for(start - 1), level_for(start)) == (level - 1, level)


@pytest.mark.parametrize(("xp", "level"), [(-5, 1), (0, 1), (105, 1), (106, 2), (466, 5), (10**9, MAX_LEVEL)])
def test_the_level_follows_from_the_experience(xp: int, level: int) -> None:
    assert level_for(xp) == level


def test_the_progress_says_how_much_of_the_level_is_done() -> None:
    progress = progress_of(466 + 38)
    assert (progress.level, progress.into_level, progress.needed) == (5, 38, 135)

    last = progress_of(total_xp_for(MAX_LEVEL) + 999)
    assert (last.level, last.into_level, last.needed) == (MAX_LEVEL, 0, None)


@pytest.mark.parametrize(("level", "following"), [(1, 10), (9, 10), (10, 25), (249, 250), (MAX_LEVEL, None)])
def test_the_next_rank_begins_at_its_level(level: int, following: int | None) -> None:
    assert next_rank_level(level) == following


#
#                                       WHAT A MESSAGE IS WORTH
#


@pytest.mark.parametrize(
    ("content", "worth"),
    [
        ("gg", True),
        ("o k", True),
        ("42", True),
        ("g", False),
        ("😀😀😀😀😀😀 !!!??", False),
        ("<:smile:123456> <a:wave:654321> <@5> <@!6> <@&7> <#8> <t:1700000000:R> </level:9>", False),
    ],
)
def test_only_a_message_that_says_something_is_worth_experience(content: str, worth: bool) -> None:
    assert is_worth_experience(make_message(content=content)) is worth


def test_a_file_or_a_sticker_is_enough() -> None:
    assert is_worth_experience(make_message(content="", attachments=[SimpleNamespace(filename="a.png", size=1)]))
    assert is_worth_experience(make_message(content="", stickers=[SimpleNamespace(id=1)]))


def test_a_message_is_rewarded_again_only_after_the_cooldown_and_never_twice_the_same() -> None:
    clock = ManualClock()
    service = ExperienceService(clock=clock, roll=lambda low, high: high)

    assert service.award(make_message(content="hello world")) == 25
    assert service.award(make_message(content="another one")) == 0  # too soon
    clock.advance(31)
    assert service.award(make_message(content="another one")) == 0  # the message right before it again
    assert service.award(make_message(content="a new one")) == 25
    clock.advance(31)
    assert service.award(make_message(content="hello world")) == 25  # the same as an older one is fine


def test_a_message_that_is_worth_nothing_does_not_start_the_cooldown() -> None:
    service = ExperienceService(clock=ManualClock(), roll=lambda low, high: low)

    assert service.award(make_message(content="k")) == 0
    assert service.award(make_message(content="", attachments=[])) == 0  # nothing to compare either
    assert service.award(make_message(content="hello there")) == 15


def test_events_and_perks_multiply_the_experience() -> None:
    service = ExperienceService(clock=ManualClock(), roll=lambda low, high: 20)
    service.multipliers.extend([lambda _: 2.0, lambda _: 1.5])

    assert service.award(make_message()) == 60


#
#                                       COUNTING
#


async def test_a_message_that_arrived_counts_for_its_author_and_the_server(written: AsyncMock) -> None:
    service = ExperienceService()

    service.credit(_record())
    service.credit(_record(id=11, xp=0))
    await service.flush()

    assert service.stats_of(5) == UserStats(20, 2)
    written.assert_awaited_once_with([UserDelta(5, 20, 2, NOW)], [UserDayDelta(5, DAY, 20, 2)], [GuildDayDelta(1, DAY, 2)])


async def test_a_message_without_an_author_or_a_server_counts_only_what_it_can(written: AsyncMock) -> None:
    service = ExperienceService()

    service.credit(_record(author_id=None))
    service.credit(_record(origin_guild_id=None, xp=0))
    await service.flush()

    written.assert_awaited_once_with([UserDelta(5, 0, 1, None)], [UserDayDelta(5, DAY, 0, 1)], [])


async def test_a_message_the_team_took_down_loses_its_experience_but_still_counts(written: AsyncMock) -> None:
    service = ExperienceService()
    service.credit(_record())

    service.revoke(_record(), True)
    service.revoke(_record(xp=0), True)
    service.revoke(_record(author_id=None), True)
    await service.flush()

    assert service.stats_of(5) == UserStats(0, 1)
    ((users, days, _),) = [call.args for call in written.await_args_list]
    assert users == [UserDelta(5, 0, 1, NOW)]
    assert days == [UserDayDelta(5, DAY, 0, 1)]


def test_a_message_counts_once_its_way_is_over_and_it_reached_a_server() -> None:
    service = ExperienceService()

    service.expect(_record())
    assert service.stats_of(5) is None
    service.settle(_record(), reached=True)
    assert service.stats_of(5) == UserStats(20, 1)

    service.expect(_record(id=11))
    service.settle(_record(id=11), reached=False)
    service.revoke(_record(id=11), False)  # it never gave anything, so there is nothing to take
    assert service.stats_of(5) == UserStats(20, 1)


@pytest.mark.parametrize(("reached", "after"), [(True, UserStats(0, 1)), (False, None)])
def test_a_message_the_team_takes_down_on_its_way_gives_no_experience(reached: bool, after: UserStats | None) -> None:
    service = ExperienceService()
    service.expect(_record())

    service.revoke(_record(), False)  # no server has it yet: nothing is taken
    assert service.stats_of(5) is None
    service.settle(_record(), reached=reached)

    assert service.stats_of(5) == after


@pytest.mark.parametrize(
    ("had", "worth", "shown"),
    [(0, 20, (1, False)), (90, 20, (2, True)), (106, 20, (2, False)), (90, 0, (1, False))],
    ids=["not yet", "reaches it", "had it already", "worth nothing"],
)
def test_a_message_says_which_level_it_brings_its_author_to(had: int, worth: int, shown: tuple[int, bool]) -> None:
    service = ExperienceService()
    service.credit(_record(xp=had))

    assert service.level_with(5, 11, worth) == shown


def test_what_is_still_on_the_way_counts_for_the_messages_after_it() -> None:
    service = ExperienceService()
    service.credit(_record(xp=70))
    for message_id, author_id in ((11, 5), (12, 6), (13, 5)):
        service.expect(_record(id=message_id, author_id=author_id))

    assert service.level_with(5, 11, 20) == (1, False)
    assert service.level_with(5, 13, 20) == (2, True)
    assert service.level_with(5, 14, 20) == (2, False)  # announced already

    service.revoke(_record(id=11), False)  # taken down on its way: it gives nothing
    assert service.level_with(5, 13, 20) == (1, False)


def test_who_has_written_is_listed() -> None:
    service = ExperienceService()
    assert service.writers() == []

    service.credit(_record())
    service.credit(_record(id=11, author_id=6))

    assert service.writers() == [5, 6]


def test_reaching_a_level_is_told_once_and_a_broken_listener_does_no_harm(caplog: pytest.LogCaptureFixture) -> None:
    service = ExperienceService()
    reached: list[tuple[int, int]] = []

    def broken(*_: int) -> None:
        raise RuntimeError("boom")

    service.level_up_listeners.extend([broken, lambda user_id, level: reached.append((user_id, level))])

    with caplog.at_level(logging.ERROR, logger="discord"):
        service.credit(_record(xp=100))
        service.credit(_record(id=11, xp=6))
        service.credit(_record(id=12, xp=1))

    assert reached == [(5, 2)]
    assert "level-up hook failed" in caplog.text
    assert service.level_of(5) == 2


def test_the_place_in_the_leaderboard_counts_those_with_more_experience() -> None:
    service = ExperienceService()
    for message_id, author_id, xp in ((1, 5, 100), (2, 6, 200), (3, 7, 200), (4, 8, 10)):
        service.credit(_record(id=message_id, author_id=author_id, xp=xp))

    assert [service.position_of(user_id) for user_id in (6, 7, 5, 8, 9)] == [1, 1, 3, 4, None]
    assert service.stats_of(9) is None and service.level_of(9) == 1


async def test_the_statistics_of_the_database_are_known_after_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(experience_module, "list_user_stats", AsyncMock(return_value=[UserStatsRecord(5, 500, 30)]))
    service = ExperienceService()

    await service.load()

    assert service.stats_of(5) == UserStats(500, 30) and service.level_of(5) == 5


#
#                                       WRITING
#


async def test_what_cannot_be_written_waits_and_goes_with_what_comes_after(
    written: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    written.side_effect = [ConnectionError("down"), None]
    service = ExperienceService()
    service.credit(_record())

    with caplog.at_level(logging.ERROR, logger="discord"):
        await service.flush()
    service.credit(_record(id=11, xp=15))
    await service.flush()

    assert "could not write the experience of 1 users" in caplog.text
    assert written.await_args_list[-1].args == (
        [UserDelta(5, 35, 2, NOW)],
        [UserDayDelta(5, DAY, 35, 2)],
        [GuildDayDelta(1, DAY, 2)],
    )


async def test_the_writer_writes_again_and_again_and_once_more_when_it_stops(
    written: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    pause = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _seconds: pause(0))
    service = ExperienceService()

    service.start()
    service.start()  # one writer only
    service.credit(_record())
    await settle()
    service.credit(_record(id=11))
    await service.stop()
    await service.stop()

    assert sum(user.messages for call in written.await_args_list for user in call.args[0]) == 2
    assert written.await_count == 2  # nothing is written while there is nothing new


async def test_stopping_in_the_middle_of_a_write_loses_nothing(written: AsyncMock) -> None:
    held = asyncio.Event()

    async def slow(*_: object) -> None:
        await held.wait()

    written.side_effect = slow
    service = ExperienceService()
    service.credit(_record())
    writing = asyncio.create_task(service.flush())
    await settle()

    writing.cancel()
    await asyncio.gather(writing, return_exceptions=True)
    written.side_effect = None
    await service.flush()

    assert written.await_args_list[-1].args[0] == [UserDelta(5, 20, 1, NOW)]
