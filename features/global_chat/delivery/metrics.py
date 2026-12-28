from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from core.enums.global_chat import QueuePriority
from features.global_chat.config import QUEUE_LATENCY_SAMPLES, QUEUE_THROUGHPUT_WINDOW_SECONDS


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """The state of the queue at one moment - what the queue page of `/global-chat` shows and what is measured."""

    pending: int
    pending_by_priority: dict[QueuePriority, int]
    throughput: float
    """Deliveries per second, averaged over the last `QUEUE_THROUGHPUT_WINDOW_SECONDS`."""
    eta_seconds: float | None
    """How long it takes to process what is pending; `None` as long as nothing was processed to tell it from."""
    first_delivery_p50: float | None
    first_delivery_p95: float | None
    last_delivery_p50: float | None
    last_delivery_p95: float | None


def _percentile(samples: deque[float], share: float) -> float | None:
    """The value that `share` (0..1) of the samples are not above, or `None` if there are no samples."""
    if not samples:
        return None
    ordered: list[float] = sorted(samples)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


class QueueMetrics:
    """What the delivery queue counts: how much is pending, how fast it is processed and how long messages take."""

    def __init__(self, clock: Callable[[], float]) -> None:
        """Start with an empty queue; `clock` is the time in seconds (monotonic)."""
        self._clock: Callable[[], float] = clock
        self._pending: dict[QueuePriority, int] = dict.fromkeys(QueuePriority, 0)
        self._completed: deque[float] = deque()
        self._first_latencies: deque[float] = deque(maxlen=QUEUE_LATENCY_SAMPLES)
        self._last_latencies: deque[float] = deque(maxlen=QUEUE_LATENCY_SAMPLES)

    @property
    def pending(self) -> int:
        """How many deliveries are not finished."""
        return sum(self._pending.values())

    def added(self, priority: QueuePriority) -> None:
        """A delivery entered the queue."""
        self._pending[priority] += 1

    def finished(self, priority: QueuePriority, *, delivered: bool) -> None:
        """A delivery left the queue; only a delivered one counts for the throughput."""
        self._pending[priority] -= 1
        if delivered:
            self._completed.append(self._clock())

    def message_done(self, first_latency: float | None, last_latency: float | None) -> None:
        """All the deliveries of a message are done - remember how long its first and its last one took."""
        if first_latency is not None:
            self._first_latencies.append(first_latency)
        if last_latency is not None:
            self._last_latencies.append(last_latency)

    def throughput(self) -> float:
        """Deliveries per second over the last window (at least one second is assumed, so a start does not look huge)."""
        now: float = self._clock()
        while self._completed and now - self._completed[0] > QUEUE_THROUGHPUT_WINDOW_SECONDS:
            self._completed.popleft()

        if not self._completed:
            return 0.0
        return len(self._completed) / max(1.0, now - self._completed[0])

    def eta_seconds(self) -> float | None:
        """How long it takes to process everything pending at the current throughput."""
        rate: float = self.throughput()
        if rate <= 0:
            return None
        return self.pending / rate

    def snapshot(self) -> MetricsSnapshot:
        """All the numbers at once."""
        return MetricsSnapshot(
            pending=self.pending,
            pending_by_priority=dict(self._pending),
            throughput=self.throughput(),
            eta_seconds=self.eta_seconds(),
            first_delivery_p50=_percentile(self._first_latencies, 0.5),
            first_delivery_p95=_percentile(self._first_latencies, 0.95),
            last_delivery_p50=_percentile(self._last_latencies, 0.5),
            last_delivery_p95=_percentile(self._last_latencies, 0.95),
        )
