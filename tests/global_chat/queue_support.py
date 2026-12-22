import asyncio
from collections.abc import Callable
from typing import Any

from core.enums.global_chat import QueuePriority
from features.global_chat.delivery.engine import DeliveryQueue, QueueSettings
from features.global_chat.delivery.jobs import DeliveryAction, DeliveryJob, JobOutcome


class ManualClock:
    """A clock and a set of timers that only move when the test says so."""

    def __init__(self) -> None:
        self.now: float = 100.0
        self.timers: list[tuple[float, Callable[[], None], ManualTimer]] = []

    def __call__(self) -> float:
        return self.now

    def call_later(self, delay: float, callback: Callable[[], None]) -> ManualTimer:
        timer = ManualTimer()
        self.timers.append((self.now + delay, callback, timer))
        return timer

    def advance(self, seconds: float) -> None:
        """Move on and run the timers that are due (the ones that were cancelled do not run)."""
        self.now += seconds
        due = [timer for timer in self.timers if timer[0] <= self.now]
        self.timers = [timer for timer in self.timers if timer[0] > self.now]
        for _, callback, timer in sorted(due, key=lambda item: item[0]):
            if not timer.cancelled:
                callback()


class ManualTimer:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class ScriptedSender:
    """A sender whose answers the test decides: by default every job succeeds with the next copy ID. A job can be made to
    wait (`hold`) until the test lets it go, or to fail (`fail`)."""

    def __init__(self) -> None:
        self.delivered: list[DeliveryJob] = []
        """The jobs that were started, in order."""
        self.failures: dict[tuple[int, int], list[BaseException]] = {}
        """The exceptions a job (by `(guild_id, message_id)`) raises, one per try."""
        self.gates: dict[tuple[int, int], asyncio.Event] = {}
        self.server_gates: dict[int, asyncio.Event] = {}
        self.next_copy = 5000

    def hold(self, guild_id: int, message_id: int) -> asyncio.Event:
        """Make the job wait until the returned event is set."""
        return self.gates.setdefault((guild_id, message_id), asyncio.Event())

    def hold_server(self, guild_id: int) -> asyncio.Event:
        """Make every job for a server wait until the returned event is set."""
        return self.server_gates.setdefault(guild_id, asyncio.Event())

    def fail(self, guild_id: int, message_id: int, *errors: BaseException) -> None:
        """Make the next tries of the job raise `errors` in turn."""
        self.failures[(guild_id, message_id)] = list(errors)

    async def deliver(self, delivery: DeliveryJob) -> int | None:
        key = (delivery.guild_id, delivery.message_id)
        self.delivered.append(delivery)
        if delivery.guild_id in self.server_gates:
            await self.server_gates[delivery.guild_id].wait()
        if key in self.gates:
            await self.gates[key].wait()
        if self.failures.get(key):
            raise self.failures[key].pop(0)
        if delivery.action is not DeliveryAction.SEND:
            return None
        self.next_copy += 1
        return self.next_copy


def job(
    guild_id: int,
    message_id: int = 1,
    action: DeliveryAction = DeliveryAction.SEND,
    priority: QueuePriority = QueuePriority.USER_MESSAGE,
) -> DeliveryJob:
    return DeliveryJob(guild_id, message_id, action, priority)


def make_queue(
    sender: ScriptedSender,
    clock: ManualClock | None = None,
    *,
    results: list[tuple[DeliveryJob, JobOutcome]] | None = None,
    gone: list[tuple[int, str]] | None = None,
    **settings: object,
) -> tuple[DeliveryQueue, ManualClock]:
    """A queue on a manual clock; `results` and `gone` collect what the hooks are told."""
    clock = clock or ManualClock()
    result_sink: list[tuple[DeliveryJob, JobOutcome]] = results if results is not None else []
    gone_sink: list[tuple[int, str]] = gone if gone is not None else []
    queue = DeliveryQueue(
        sender,
        settings=QueueSettings(**settings),  # type: ignore[arg-type]
        clock=clock,
        call_later=clock.call_later,
        on_result=(lambda finished, outcome: result_sink.append((finished, outcome))) if results is not None else None,
        on_target_gone=(lambda guild, reason: gone_sink.append((guild, reason))) if gone is not None else None,
    )
    return queue, clock


async def settle(times: int = 20) -> None:
    """Let the workers and the tasks they wake up run until nothing is left to do."""
    for _ in range(times):
        await asyncio.sleep(0)


def last_await(mock: Any) -> Any:
    """The arguments of the last await of an `AsyncMock` (it must have been awaited)."""
    assert mock.await_args is not None
    return mock.await_args


def pinged(mock: Any) -> dict[str, Any]:
    """Whom the last await of a send or edit lets Discord ping, as Discord is told: `parse` names the kinds that are pinged
    as a whole (`everyone`, `roles`, `users`), `users` and `roles` the single ones by ID. `{"parse": []}` pings nobody."""
    return dict(last_await(mock).kwargs["allowed_mentions"].to_dict())
