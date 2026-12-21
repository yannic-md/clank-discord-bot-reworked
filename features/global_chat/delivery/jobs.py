import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from core.enums.global_chat import DeliveryStatus, QueuePriority


class DeliveryAction(StrEnum):
    """What a delivery does on one server."""

    SEND = "send"
    EDIT = "edit"
    DELETE = "delete"


@dataclass(eq=False, slots=True)
class DeliveryJob:
    """One thing to do on one connected server: send, edit or delete the copy of a Global-Chat message.

    `payload` is whatever the sender needs (the rendered message, the new text, ...) - the queue does not look at it.
    `copy_id` is the Discord message ID of the copy that an edit or a delete is about; if it is `None` the sender finds it.
    """

    guild_id: int
    message_id: int
    action: DeliveryAction
    priority: QueuePriority
    payload: Any = None
    copy_id: int | None = None


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """What became of a job. `reason` tells why a job was `FAILED` or `SKIPPED`."""

    status: DeliveryStatus
    webhook_message_id: int | None = None
    reason: str | None = None
    attempts: int = 0


class DeliveryError(Exception):
    """A delivery could not be made. The sender raises one of the subclasses; any other error counts as `TransientError`."""


class TransientError(DeliveryError):
    """Discord failed for a reason that may pass (a server error, a timeout): the delivery is tried again later."""


class PermanentError(DeliveryError):
    """The job can never succeed as it is (Discord refused the message itself): it fails at once and is not tried again."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason: str = reason


class MessageGoneError(PermanentError):
    """The copy that an edit is about does not exist (any more): there is nothing to edit."""


class TargetPausedError(DeliveryError):
    """The server cannot be sent to for now, and it is nobody's fault (its thread is locked): the delivery is skipped,
    nothing counts against the server and it is not disabled."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason: str = reason


class RateLimitedError(DeliveryError):
    """Discord answered 429 and discord.py gave up waiting: the server is not sent to for `retry_after` seconds."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited for {retry_after:.2f}s")
        self.retry_after: float = retry_after


class TargetGoneError(DeliveryError):
    """The webhook or its channel is not usable (404/401/403) - sending again would only count as an invalid request.

    A `definitive` error (the webhook or channel does not exist) disables the server at once; the others (403) only
    after several in a row, because an admin may have changed a permission for a moment.
    """

    def __init__(self, reason: str, *, definitive: bool) -> None:
        super().__init__(reason)
        self.reason: str = reason
        self.definitive: bool = definitive


@dataclass(slots=True)
class BatchResult:
    """What became of all the jobs of one `DeliveryQueue.enqueue_batch` call."""

    message_id: int
    outcomes: dict[int, JobOutcome]
    """The outcome of the job of every server (a server has one job per batch)."""
    first_latency: float | None
    """Seconds from the arrival of the message until its first successful delivery (`None` if there was none)."""
    last_latency: float | None
    """Seconds from the arrival of the message until its last successful delivery."""


@dataclass(eq=False, slots=True)
class Batch:
    """The jobs of one message: something to wait on until all of them are done.

    `await batch.wait()` gives the `BatchResult`. If the queue is stopped first, it raises `asyncio.CancelledError` - the
    caller must not take that as "delivered" (the original message of the user stays, the bot resumes it after a restart).
    """

    message_id: int
    total: int
    received_at: float
    future: asyncio.Future[BatchResult]
    outcomes: dict[int, JobOutcome] = field(default_factory=dict)
    done: int = 0
    first_done_at: float | None = None
    last_done_at: float | None = None
    sends: bool = True
    """Whether the jobs are copies of a message that are sent (an edit or a delete is no message that waits)."""

    @property
    def remaining(self) -> int:
        """How many jobs of the batch are not done."""
        return self.total - self.done

    async def wait(self) -> BatchResult:
        """Wait until every job of the batch is done."""
        return await self.future
