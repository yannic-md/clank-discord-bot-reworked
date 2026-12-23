import asyncio
import itertools
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from logging import Logger
from typing import Protocol

from core.enums.global_chat import DeliveryStatus, QueuePriority
from features.global_chat.config import (
    PRIORITY_DELAY_SECONDS,
    QUEUE_FORBIDDEN_STRIKES,
    QUEUE_MAX_ATTEMPTS,
    QUEUE_MAX_ETA_SECONDS,
    QUEUE_MAX_PENDING,
    QUEUE_MAX_RATE_LIMIT_WAITS,
    QUEUE_RETRY_BASE_SECONDS,
    QUEUE_RETRY_MAX_SECONDS,
    QUEUE_WORKERS,
)
from features.global_chat.delivery.jobs import (
    Batch,
    BatchResult,
    DeliveryAction,
    DeliveryError,
    DeliveryJob,
    JobOutcome,
    PermanentError,
    RateLimitedError,
    TargetGoneError,
    TargetPausedError,
)
from features.global_chat.delivery.metrics import MetricsSnapshot, QueueMetrics

logger: Logger = logging.getLogger("discord")


class DeliverySender(Protocol):
    """Does the actual work of a job on Discord (see `WebhookSender`); the queue only decides when and in which order."""

    async def deliver(self, job: DeliveryJob, /) -> int | None:
        """Do the job. Returns the Discord message ID of the copy that was sent (`None` for an edit or a delete).

        Raises:
            DeliveryError: The job failed - `RateLimitedError`, `TargetGoneError` or `TransientError`; every other
                exception is handled like a `TransientError`.
        """
        ...


class Cancellable(Protocol):
    """What the queue needs of a timer."""

    def cancel(self) -> None:
        """Stop the timer."""
        ...


CallLater = Callable[[float, Callable[[], None]], Cancellable]
ResultHook = Callable[[DeliveryJob, JobOutcome], None]
GoneHook = Callable[[int, str], None]


@dataclass(frozen=True, slots=True)
class QueueSettings:
    """The numbers that tune the queue (the defaults are the ones of `features.global_chat.config`)."""

    workers: int = QUEUE_WORKERS
    max_attempts: int = QUEUE_MAX_ATTEMPTS
    retry_base_seconds: float = QUEUE_RETRY_BASE_SECONDS
    retry_max_seconds: float = QUEUE_RETRY_MAX_SECONDS
    max_rate_limit_waits: int = QUEUE_MAX_RATE_LIMIT_WAITS
    forbidden_strikes: int = QUEUE_FORBIDDEN_STRIKES
    max_pending: int = QUEUE_MAX_PENDING
    max_eta_seconds: float = QUEUE_MAX_ETA_SECONDS
    priority_delay: Mapping[QueuePriority, float] = field(default_factory=lambda: dict(PRIORITY_DELAY_SECONDS))


class _Entry:
    """A job on its way through the queue."""

    __slots__ = ("attempts", "batch", "cancelled", "finished", "job", "key", "lane", "seq", "started", "waits")

    def __init__(self, job: DeliveryJob, batch: Batch, lane: _Lane, key: float, seq: int) -> None:
        self.job: DeliveryJob = job
        self.batch: Batch = batch
        self.lane: _Lane = lane
        self.key: float = key
        """What the queue orders by: the time of arrival plus the delay of the priority - the smaller, the sooner."""
        self.seq: int = seq
        self.attempts: int = 0
        self.waits: int = 0
        """How often a 429 sent the job back."""
        self.started: bool = False
        self.cancelled: bool = False
        self.finished: bool = False


class _Lane:
    """The jobs of one server. A lane does one job at a time, so the order of the chat stays the same on every server,
    and a server that is slow or limited holds up nobody else."""

    __slots__ = ("blocked_until", "busy", "dead", "guild_id", "pending", "sends", "strikes", "timer")

    def __init__(self, guild_id: int) -> None:
        self.guild_id: int = guild_id
        self.pending: list[_Entry] = []
        """The jobs that wait for their turn."""
        self.busy: bool = False
        """A job of the lane is on its way to a worker, or running."""
        self.blocked_until: float = 0.0
        """The server is not sent to before this time (a rate limit, or the pause before a new try)."""
        self.timer: Cancellable | None = None
        self.sends: dict[int, _Entry] = {}
        """The unfinished sends by message ID: an edit or a delete of a message must not overtake its send."""
        self.strikes: int = 0
        self.dead: bool = False
        """The server is disabled: its jobs are skipped."""


class DeliveryQueue:
    """Brings the messages of the Global-Chat to the connected servers - fast, in order and within Discord's rate limits.

    Every server has a *lane* (FIFO, one job at a time); a pool of workers takes the next job of any free lane, the
    most important first (`QueuePriority`, with aging so nothing starves). A 429 pauses only the lane it came from,
    a webhook that does not exist any more disables the server instead of being hit again and again. discord.py itself
    keeps the buckets of every webhook (its lock per webhook waits for the reset the headers announce), the queue
    handles what is left: the lane that was told to wait, a failure that is tried again, a target that is gone.
    """

    def __init__(
        self,
        sender: DeliverySender,
        *,
        settings: QueueSettings | None = None,
        clock: Callable[[], float] = time.monotonic,
        call_later: CallLater | None = None,
        on_result: ResultHook | None = None,
        on_target_gone: GoneHook | None = None,
    ) -> None:
        """Create a queue that is not running yet (see `start`).

        Args:
            sender: Does the jobs.
            settings: The tuning; the defaults of `features.global_chat.config` if omitted.
            clock: The time in seconds, monotonic.
            call_later: Runs a function after a delay (`loop.call_later`); injectable for tests.
            on_result: Called for every job that is done, with its outcome (stores what became of the copy).
            on_target_gone: Called with the server and the reason when a server got disabled.
        """
        self._sender: DeliverySender = sender
        self.settings: QueueSettings = settings or QueueSettings()
        self._clock: Callable[[], float] = clock
        self._call_later: CallLater = call_later or self._loop_call_later
        self._on_result: ResultHook | None = on_result
        self._on_target_gone: GoneHook | None = on_target_gone
        self.metrics: QueueMetrics = QueueMetrics(clock)
        self._lanes: dict[int, _Lane] = {}
        self._ready: asyncio.PriorityQueue[tuple[float, int, _Entry]] = asyncio.PriorityQueue()
        self._workers: list[asyncio.Task[None]] = []
        self._batches: set[Batch] = set()
        self._sequence = itertools.count()

    @staticmethod
    def _loop_call_later(delay: float, callback: Callable[[], None]) -> Cancellable:
        return asyncio.get_running_loop().call_later(delay, callback)

    #
    #                                       LIFECYCLE
    #

    def start(self) -> None:
        """Start the workers (inside the running event loop). Does nothing if they are running already."""
        if self._workers:
            return
        self._workers = [asyncio.create_task(self._work()) for _ in range(self.settings.workers)]

    async def stop(self) -> None:
        """Stop the workers. What is still pending is dropped - the batches are cancelled, so whoever waits on one knows
        the messages were not delivered (they are resumed after a restart)."""
        workers, self._workers = self._workers, []
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

        for lane in self._lanes.values():
            timer = lane.timer
            if timer is not None:
                timer.cancel()
                lane.timer = None

        for batch in self._batches:
            batch.future.cancel()
        self._batches.clear()

    #
    #                                       INTAKE
    #

    def enqueue_batch(self, message_id: int, jobs: Sequence[DeliveryJob], *, received_at: float | None = None) -> Batch:
        """Queue the jobs of one message (one per server) and return the batch to wait on.

        `received_at` is when the message arrived (the clock of the queue): the latency is measured from there.
        """
        now: float = self._clock()
        batch: Batch = Batch(
            message_id=message_id,
            total=len(jobs),
            received_at=now if received_at is None else received_at,
            future=asyncio.get_running_loop().create_future(),
            sends=any(job.action is DeliveryAction.SEND for job in jobs),
        )
        self._batches.add(batch)

        for job in jobs:
            self._add(job, batch, now)

        if not jobs:
            self._complete(batch)
        return batch

    def revive(self, guild_id: int) -> None:
        """Send to a server that was disabled again (it was repaired, its admins ran the setup)."""
        lane: _Lane | None = self._lanes.get(guild_id)
        if lane is not None:
            lane.dead = False
            lane.strikes = 0
            lane.blocked_until = 0.0

    def forget(self, guild_id: int) -> None:
        """A server left the Global-Chat: drop its lane (what is still queued for it is skipped)."""
        lane: _Lane | None = self._lanes.get(guild_id)
        if lane is None:
            return

        self._disable(lane, "removed", notify=False)
        if not lane.busy:
            del self._lanes[guild_id]

    #
    #                                       STATE
    #

    @property
    def saturated(self) -> bool:
        """Whether the queue is so full that the intake should slow down instead of growing it."""
        if self.metrics.pending >= self.settings.max_pending:
            return True

        eta: float | None = self.metrics.eta_seconds()
        return eta is not None and eta > self.settings.max_eta_seconds

    def snapshot(self) -> MetricsSnapshot:
        """The numbers of the queue (pending, throughput, estimated time, latency)."""
        return self.metrics.snapshot()

    def unfinished_send_guilds(self, message_id: int) -> set[int]:
        """The servers whose copy of a message is still on its way (waiting or being sent, but not cancelled)."""
        found: set[int] = set()
        for guild_id, lane in self._lanes.items():
            send: _Entry | None = lane.sends.get(message_id)
            if send is not None and not send.cancelled:
                found.add(guild_id)
        return found

    def unfinished_send_payload(self, message_id: int, guild_id: int) -> object | None:
        """What is on its way to one of the servers of `unfinished_send_guilds`; `None` if nothing is."""
        lane: _Lane | None = self._lanes.get(guild_id)
        send: _Entry | None = lane.sends.get(message_id) if lane is not None else None
        return send.job.payload if send is not None and not send.cancelled else None

    def cancel_unsent(self, message_id: int) -> int:
        """Take back the copies of a message that were not started yet - they never reach their servers. A copy that is
        being sent right now cannot be taken back (see `unfinished_send_guilds`: it has to be deleted afterwards).
        Returns how many were cancelled."""
        cancelled: int = 0
        for lane in self._lanes.values():
            send: _Entry | None = lane.sends.get(message_id)
            if send is not None and not send.started and not send.cancelled:
                self._cancel_send(send)
                cancelled += 1
        return cancelled

    @property
    def pending_messages(self) -> int:
        """How many messages are on their way to the servers (one message is many deliveries)."""
        return sum(1 for batch in self._batches if batch.sends)

    def position_of(self, message_id: int) -> int | None:
        """The place of a message in the line of the messages that are on their way (1 = the one that came first), or `None`
        if it is not one of them. The line is the order the messages arrived in."""
        for batch in self._batches:
            if batch.message_id == message_id and batch.sends:
                key: tuple[float, int] = (batch.received_at, batch.message_id)
                return 1 + sum(1 for other in self._batches if other.sends and (other.received_at, other.message_id) < key)
        return None

    def progress_of(self, message_id: int) -> tuple[int, int] | None:
        """`(deliveries still to do, deliveries in total)` of a message that is in the queue, or `None` if it is not."""
        for batch in self._batches:
            if batch.message_id == message_id:
                return batch.remaining, batch.total
        return None

    #
    #                                       LANES AND ORDER
    #

    def _add(self, job: DeliveryJob, batch: Batch, now: float) -> None:
        """Put a job into the lane of its server."""
        lane: _Lane = self._lanes.setdefault(job.guild_id, _Lane(job.guild_id))
        entry = _Entry(job, batch, lane, now + self.settings.priority_delay[job.priority], next(self._sequence))
        self.metrics.added(job.priority)

        if lane.dead:
            self._finish(entry, JobOutcome(DeliveryStatus.SKIPPED, reason="target_gone"))
            return

        if job.action is DeliveryAction.DELETE:
            send: _Entry | None = lane.sends.get(job.message_id)
            if send is not None and not send.started:
                # the message did not reach this server yet: it never will, so there is nothing to delete either
                self._cancel_send(send)
                self._finish(entry, JobOutcome(DeliveryStatus.SKIPPED, reason="cancelled"))
                return

        if job.action is DeliveryAction.SEND:
            lane.sends[job.message_id] = entry
        lane.pending.append(entry)
        self._advance(lane)

    def _cancel_send(self, send: _Entry) -> None:
        """Take a send back that did not start. One that is waiting in the lane is finished here, one that is already
        on its way to a worker is dropped by the worker."""
        send.cancelled = True
        if send in send.lane.pending:
            send.lane.pending.remove(send)
            self._finish(send, JobOutcome(DeliveryStatus.SKIPPED, reason="cancelled"))

    def _advance(self, lane: _Lane) -> None:
        """Hand the next job of a free lane to the workers - the best one that may run: an edit or a delete waits for the
        send of its message."""
        if lane.busy or lane.dead:
            return

        best: _Entry | None = None
        for entry in lane.pending:
            if entry.job.action is not DeliveryAction.SEND and entry.job.message_id in lane.sends:
                continue
            if best is None or (entry.key, entry.seq) < (best.key, best.seq):
                best = entry

        if best is None:
            return

        lane.pending.remove(best)
        lane.busy = True
        delay: float = lane.blocked_until - self._clock()
        if delay > 0:
            lane.timer = self._call_later(delay, partial(self._release, lane, best))
        else:
            self._ready.put_nowait((best.key, best.seq, best))

    def _release(self, lane: _Lane, entry: _Entry) -> None:
        """The pause of a lane is over: the job goes to the workers."""
        lane.timer = None
        self._ready.put_nowait((entry.key, entry.seq, entry))

    def _free(self, lane: _Lane) -> None:
        """A job of the lane is over: the next one may go."""
        lane.busy = False
        self._advance(lane)

    #
    #                                       WORK
    #

    async def _work(self) -> None:
        """A worker: takes the most important ready job, does it, and goes on - whatever goes wrong with one job."""
        while True:
            _, _, entry = await self._ready.get()
            # noinspection PyBroadException
            try:
                await self._run(entry)
            except Exception:
                logger.exception("Global-Chat delivery to server %s crashed", entry.job.guild_id)
                self._finish(entry, JobOutcome(DeliveryStatus.FAILED, reason="crashed", attempts=entry.attempts))
                self._free(entry.lane)

    async def _run(self, entry: _Entry) -> None:
        """Do one job and decide what comes of it."""
        lane: _Lane = entry.lane
        if entry.cancelled or lane.dead:
            self._finish(entry, JobOutcome(DeliveryStatus.SKIPPED, reason="cancelled" if entry.cancelled else "target_gone"))
            self._free(lane)
            return

        entry.started = True
        entry.attempts += 1
        try:
            copy_id: int | None = await self._sender.deliver(entry.job)
        except RateLimitedError as error:
            self._retry(entry, error.retry_after, rate_limited=True, reason="rate_limited")
        except TargetGoneError as error:
            self._target_gone(entry, error)
        except TargetPausedError as error:
            self._finish(entry, JobOutcome(DeliveryStatus.SKIPPED, reason=error.reason, attempts=entry.attempts))
        except PermanentError as error:
            self._finish(entry, JobOutcome(DeliveryStatus.FAILED, reason=error.reason, attempts=entry.attempts))
        except Exception as error:
            if not isinstance(error, DeliveryError):
                logger.warning("Global-Chat delivery to server %s failed: %r", lane.guild_id, error)
            self._retry(entry, self._backoff(entry.attempts), rate_limited=False, reason=type(error).__name__)
        else:
            lane.strikes = 0
            self._finish(entry, JobOutcome(DeliveryStatus.SENT, copy_id, attempts=entry.attempts))

        self._free(lane)

    def _backoff(self, attempts: int) -> float:
        """The pause before the next try of a job that was tried `attempts` times."""
        return min(self.settings.retry_base_seconds * 2.0 ** (attempts - 1), self.settings.retry_max_seconds)

    def _retry(self, entry: _Entry, delay: float, *, rate_limited: bool, reason: str) -> None:
        """Send a job back to its lane to be tried again after `delay`, unless it was tried too often."""
        lane: _Lane = entry.lane
        if rate_limited:
            entry.waits += 1
            entry.attempts -= 1  # being told to wait is no failed try
            exhausted: bool = entry.waits > self.settings.max_rate_limit_waits
        else:
            exhausted = entry.attempts >= self.settings.max_attempts

        if exhausted:
            self._finish(entry, JobOutcome(DeliveryStatus.FAILED, reason=reason, attempts=entry.attempts))
            return

        lane.blocked_until = max(lane.blocked_until, self._clock() + delay)
        entry.started = False
        lane.pending.append(entry)

    def _target_gone(self, entry: _Entry, error: TargetGoneError) -> None:
        """The webhook or its channel refused the job: it fails, and the server is disabled once that is certain."""
        lane: _Lane = entry.lane
        lane.strikes = self.settings.forbidden_strikes if error.definitive else lane.strikes + 1
        self._finish(entry, JobOutcome(DeliveryStatus.FAILED, reason=error.reason, attempts=entry.attempts))

        if lane.strikes >= self.settings.forbidden_strikes:
            self._disable(lane, error.reason)

    def _disable(self, lane: _Lane, reason: str, *, notify: bool = True) -> None:
        """Stop sending to a server: what waits for it is skipped, and whoever cares is told."""
        lane.dead = True
        for entry in list(lane.pending):
            lane.pending.remove(entry)
            self._finish(entry, JobOutcome(DeliveryStatus.SKIPPED, reason="target_gone"))

        on_target_gone = self._on_target_gone
        if notify and on_target_gone is not None:
            # noinspection PyBroadException
            try:
                on_target_gone(lane.guild_id, reason)
            except Exception:
                logger.exception("Global-Chat could not handle the loss of server %s", lane.guild_id)

    #
    #                                       RESULTS
    #

    def _finish(self, entry: _Entry, outcome: JobOutcome) -> None:
        """A job is over for good."""
        if entry.finished:
            return
        entry.finished = True

        job: DeliveryJob = entry.job
        lane: _Lane = entry.lane
        if lane.sends.get(job.message_id) is entry:
            del lane.sends[job.message_id]

        delivered: bool = outcome.status is DeliveryStatus.SENT
        self.metrics.finished(job.priority, delivered=delivered)

        batch: Batch = entry.batch
        batch.done += 1
        batch.outcomes[job.guild_id] = outcome
        if delivered:
            now: float = self._clock()
            batch.first_done_at = batch.first_done_at if batch.first_done_at is not None else now
            batch.last_done_at = now

        on_result = self._on_result
        if on_result is not None:
            # noinspection PyBroadException
            try:
                on_result(job, outcome)
            except Exception:
                logger.exception("Global-Chat could not store the result of a delivery to server %s", job.guild_id)

        if batch.remaining <= 0:
            self._complete(batch)

    def _complete(self, batch: Batch) -> None:
        """Every job of a batch is done: measure it and wake whoever waits."""
        self._batches.discard(batch)
        first_done: float | None = batch.first_done_at
        last_done: float | None = batch.last_done_at
        first: float | None = None if first_done is None else first_done - batch.received_at
        last: float | None = None if last_done is None else last_done - batch.received_at
        self.metrics.message_done(first, last)

        if not batch.future.done():
            batch.future.set_result(BatchResult(batch.message_id, batch.outcomes, first, last))
