import time
from collections.abc import Callable
from datetime import UTC, datetime

# 2026-01-01T00:00:00Z in milliseconds: the time part of an ID counts from here (41 bits last about 69 years).
EPOCH_MS: int = 1_767_225_600_000
SEQUENCE_BITS: int = 12
SEQUENCE_MASK: int = (1 << SEQUENCE_BITS) - 1


def utc_now() -> datetime:
    """The current time in UTC as the *naive* datetime the database stores (the models have no time zones)."""
    return datetime.now(UTC).replace(tzinfo=None)


class IdGenerator:
    """Makes the IDs of Global-Chat messages: increasing numbers that need no database, like Discord's snowflakes.

    An ID is the milliseconds since `EPOCH_MS` followed by a counter for the IDs of the same millisecond, so it is
    ordered by time, unique within the process and fits in 53 bits (a safe integer even for JavaScript). A clock that
    steps back never makes an ID smaller than the one before it.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        """Start with no ID made yet; `clock` returns the time in seconds."""
        self._clock: Callable[[], float] = clock
        self._last_ms: int = -1
        self._sequence: int = 0

    def next_id(self) -> int:
        """The next ID."""
        now_ms: int = int(self._clock() * 1000) - EPOCH_MS
        if now_ms <= self._last_ms:
            now_ms = self._last_ms
            self._sequence = (self._sequence + 1) & SEQUENCE_MASK
            if self._sequence == 0:  # all 4096 IDs of this millisecond are used: go on in the next one
                now_ms += 1
        else:
            self._sequence = 0

        self._last_ms = now_ms
        return (now_ms << SEQUENCE_BITS) | self._sequence


_generator: IdGenerator = IdGenerator()


def new_message_id() -> int:
    """A new, unused ID for a Global-Chat message."""
    return _generator.next_id()
