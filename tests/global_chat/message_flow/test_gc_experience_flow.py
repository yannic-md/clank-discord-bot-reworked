import asyncio
from unittest.mock import AsyncMock

import pytest

from core.enums.global_chat import QueuePriority
from core.enums.language import SupportedLanguage
from features.global_chat.delivery.jobs import PermanentError
from features.global_chat.levels.experience import UserStats
from features.global_chat.message_flow import pipeline as pipeline_module
from tests.global_chat.flow_support import World
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import settle

ENGLISH, GERMAN = SupportedLanguage.ENGLISH, SupportedLanguage.GERMAN


async def _taken_down(world: World) -> None:
    """The team deletes the message that was written last."""
    # noinspection PyProtectedMember
    record = await world.runtime.store.message(world.runtime.store._messages[-1].id)
    assert record is not None
    await world.actions.delete_everywhere(record, deleted_by=99, reason="team", priority=QueuePriority.MODERATION_DELETE)


def _connected(world: World) -> World:
    world.server(1, ENGLISH)
    world.server(2, GERMAN)
    world.runtime.store.flush = AsyncMock()  # no database
    return world


def _write(world: World, message_id: int, author_id: int = 5) -> asyncio.Task[None]:
    message = make_message(message_id=message_id, author_id=author_id, content=f"hello number {message_id}")
    return asyncio.create_task(world.pipeline.handle(message))


async def test_a_delivered_message_the_team_deletes_loses_its_experience(world: World) -> None:
    await _connected(world).say("hello there")
    given: UserStats | None = world.runtime.experience.stats_of(5)
    assert given is not None and given.xp > 0

    await _taken_down(world)

    assert world.runtime.experience.stats_of(5) == UserStats(0, 1)


@pytest.mark.usefixtures("world")  # (it replaces the database)
async def test_a_message_deleted_before_any_server_had_it_costs_its_author_nothing() -> None:
    busy = _connected(World(workers=1))
    gate = busy.sender.hold_server(1)  # the only worker is busy with the message of somebody else
    first = _write(busy, 1, author_id=6)
    await settle()
    second = _write(busy, 2)
    await settle()

    await _taken_down(busy)
    gate.set()
    await asyncio.wait_for(asyncio.gather(first, second), 1)
    await busy.queue.stop()

    assert busy.runtime.experience.stats_of(5) is None
    other: UserStats | None = busy.runtime.experience.stats_of(6)
    assert other is not None and other.xp > 0


async def test_a_message_deleted_while_on_its_way_counts_but_gives_nothing(world: World) -> None:
    _connected(world)
    gate = world.sender.hold_server(2)
    task = _write(world, 1)
    await settle()  # server 1 has it, server 2 not yet

    await _taken_down(world)
    gate.set()
    await asyncio.wait_for(task, 1)

    assert world.runtime.experience.stats_of(5) == UserStats(0, 1)


async def test_a_message_no_server_could_be_sent_gives_and_takes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connected(world)
    monkeypatch.setattr(pipeline_module, "new_message_id", lambda: 500)
    for guild_id in (1, 2):
        world.sender.fail(guild_id, 500, PermanentError("refused"))
    await asyncio.wait_for(_write(world, 1), 1)

    await _taken_down(world)

    assert world.runtime.experience.stats_of(5) is None
