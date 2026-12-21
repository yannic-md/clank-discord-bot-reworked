from datetime import datetime

from features.global_chat.common import ids
from features.global_chat.common.ids import EPOCH_MS, SEQUENCE_BITS, IdGenerator, new_message_id, utc_now


class Clock:
    """A clock that only moves when the test says so (seconds, like `time.time`)."""

    def __init__(self, milliseconds: int) -> None:
        self.milliseconds = milliseconds

    def __call__(self) -> float:
        return self.milliseconds / 1000


def _time_part(message_id: int) -> int:
    return (message_id >> SEQUENCE_BITS) + EPOCH_MS


def test_an_id_carries_the_time_it_was_made_at() -> None:
    generator = IdGenerator(Clock(EPOCH_MS + 5_000))

    assert _time_part(generator.next_id()) == EPOCH_MS + 5_000


def test_ids_of_the_same_millisecond_differ_and_keep_counting() -> None:
    generator = IdGenerator(Clock(EPOCH_MS + 1))

    made = [generator.next_id() for _ in range(5)]

    assert made == sorted(set(made))
    assert made[1] - made[0] == 1


def test_the_counter_starts_over_in_a_new_millisecond() -> None:
    clock = Clock(EPOCH_MS + 1)
    generator = IdGenerator(clock)
    generator.next_id()
    generator.next_id()

    clock.milliseconds += 1

    assert generator.next_id() & ((1 << SEQUENCE_BITS) - 1) == 0


def test_a_millisecond_that_ran_out_of_ids_goes_on_in_the_next_one() -> None:
    generator = IdGenerator(Clock(EPOCH_MS + 1))
    made = [generator.next_id() for _ in range(1 << SEQUENCE_BITS)]
    after = generator.next_id()

    assert len(set(made)) == len(made)
    assert _time_part(after) == EPOCH_MS + 2
    assert after > made[-1]


def test_a_clock_that_steps_back_never_makes_a_smaller_id() -> None:
    clock = Clock(EPOCH_MS + 100)
    generator = IdGenerator(clock)
    before = generator.next_id()

    clock.milliseconds = EPOCH_MS + 40

    assert generator.next_id() > before


def test_the_ids_fit_into_53_bits() -> None:
    assert IdGenerator(Clock(EPOCH_MS + 69 * 365 * 24 * 3600 * 1000)).next_id() < 1 << 53


def test_new_message_ids_are_increasing() -> None:
    first, second = new_message_id(), new_message_id()

    assert second > first
    assert ids._generator.next_id() > second


def test_the_time_of_the_database_is_a_naive_utc_datetime() -> None:
    now = utc_now()

    assert isinstance(now, datetime)
    assert now.tzinfo is None
