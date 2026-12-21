from types import SimpleNamespace
from typing import Any

import pytest

from features.global_chat.config import DUPLICATE_OTHER_USER_WINDOW_SECONDS, DUPLICATE_WINDOW_SECONDS
from features.global_chat.safety import duplicates as duplicates_module
from features.global_chat.safety.duplicates import DuplicateGuard, fingerprint
from features.global_chat.safety.guards import PRIORITY_COOLDOWN, PRIORITY_DUPLICATE, PRIORITY_FOREIGN, Verdict
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock
from tests.global_chat.runtime_support import connect, make_runtime

CONFIG: Any = connect(make_runtime())


def _file(name: str, size: int) -> SimpleNamespace:
    return SimpleNamespace(filename=name, size=size)


async def _check(guard: DuplicateGuard, message: Any) -> Verdict | None:
    return await guard(message, CONFIG)


#
#                                       WHAT MAKES TWO MESSAGES THE SAME
#


def test_the_text_is_compared_as_it_was_written_without_the_white_space_between_the_words() -> None:
    assert fingerprint(make_message(content="Hello   there \n world")) == fingerprint(
        make_message(content="Hello there world")
    )
    assert fingerprint(make_message(content="Hello")) != fingerprint(make_message(content="hello"))  # (not 1:1)
    assert fingerprint(make_message(content="Hello")) != fingerprint(make_message(content="Hello!"))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Join my server 4821", "Join my server 9937"),  # a random number at the end ...
        ("4821 Join my server", "9937 Join my server"),  # ... or at the start
        ("Join my server #4821", "Join my server [55555]"),  # with signs around it
        ("Join my server 4821!", "Join my server 77210"),
        ("Join my server 4821 55555", "Join my server"),  # several, or none at all
        ("Join my server spam48291", "Join my server spam99172"),  # stuck to the last word
        ("Free   nitro   for you 123", "Free nitro for you 456"),  # (and the white space is no help either)
    ],
)
def test_a_random_number_at_the_start_or_the_end_does_not_make_another_message(first: str, second: str) -> None:
    assert fingerprint(make_message(content=first)) == fingerprint(make_message(content=second))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("I have 3 cats today friend", "I have 4 cats today friend"),  # a number inside the sentence counts
        ("I have 300 cats at home now", "I have 400 cats at home now"),
        ("Meet me at the park 12:30", "Meet me at the park 13:00"),  # a time
        ("Meet me at the park 12", "Meet me at the park 13"),  # a short number: a count, a score
        ("Level 150", "Level 160"),  # (too little text is left to tell a bot from a person)
        ("gg 123", "gg 456"),
        ("Votes so far 105", "Votes so far 106"),
        ("123456", "654321"),  # (only a number)
        ("I just bought an rtx3080", "I just bought an rtx3090"),  # (a name with a number)
        ("Join my server 4821", "Leave my server 4821"),  # (the words are what counts)
        ("Join my server 4821", "Join my server now 4821"),
        ("the price is 3.50", "the price is 4.20"),
    ],
)
def test_numbers_that_can_mean_something_make_another_message(first: str, second: str) -> None:
    assert fingerprint(make_message(content=first)) != fingerprint(make_message(content=second))


def test_a_file_has_to_be_the_same_whatever_the_number_in_the_text() -> None:
    cat, dog = _file("cat.png", 100), _file("dog.png", 200)

    assert fingerprint(make_message(content="Look at this one 4821", attachments=[cat])) == fingerprint(
        make_message(content="Look at this one 9937", attachments=[cat])
    )
    assert fingerprint(make_message(content="Look at this one 4821", attachments=[cat])) != fingerprint(
        make_message(content="Look at this one 9937", attachments=[dog])
    )


async def test_a_bot_that_changes_the_number_every_time_is_stopped_for_one_user_and_for_many() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    first = make_message(content="Free nitro here: claim it now 48213", author_id=5)
    assert await _check(guard, first) is None
    guard.remember(first)

    own = make_message(content="Free nitro here: claim it now 90114", author_id=5)
    other = make_message(content="Free nitro here: claim it now 70021", author_id=6)
    assert await _check(guard, own) == Verdict("duplicate")
    assert await _check(guard, other) == Verdict("duplicate_other")


def test_the_files_and_the_stickers_are_part_of_it_in_any_order() -> None:
    a, b = _file("a.png", 1), _file("b.png", 2)

    assert fingerprint(make_message(content="", attachments=[a, b])) == fingerprint(
        make_message(content="", attachments=[b, a])
    )
    assert fingerprint(make_message(content="", attachments=[a])) != fingerprint(make_message(content="", attachments=[b]))
    assert fingerprint(make_message(content="", attachments=[_file("a.png", 1)])) != fingerprint(
        make_message(content="", attachments=[_file("a.png", 2)])  # (same name, other file)
    )
    sticker = SimpleNamespace(id=7)
    assert fingerprint(make_message(content="", stickers=[sticker])) != fingerprint(make_message(content="", stickers=[]))


def test_a_message_with_nothing_in_it_has_nothing_to_compare() -> None:
    assert fingerprint(make_message(content="   ")) is None
    assert fingerprint(make_message(content="", poll=object())) is None


#
#                                       THE GUARD
#


async def test_the_message_right_after_the_same_message_of_the_same_user_is_a_duplicate() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    first = make_message(content="Free nitro here!")

    assert await _check(guard, first) is None  # (nothing came before)
    guard.remember(first)

    assert await _check(guard, make_message(content="Free nitro here!", message_id=2)) == Verdict("duplicate")
    assert await _check(guard, make_message(content="Free   nitro  here!", message_id=3)) == Verdict("duplicate")


async def test_something_else_in_between_makes_it_no_duplicate() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    guard.remember(make_message(content="A"))
    guard.remember(make_message(content="B"))

    assert await _check(guard, make_message(content="A")) is None  # A, B, A is fine: only the one right before counts


async def test_the_same_message_of_another_user_right_after_it_is_a_duplicate_too() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    guard.remember(make_message(content="Join my server!", author_id=5))

    assert await _check(guard, make_message(content="Join my server!", author_id=6)) == Verdict("duplicate_other")
    assert await _check(guard, make_message(content="join my server!", author_id=6)) is None  # (not 1:1)


async def test_many_accounts_that_paste_the_same_text_are_stopped_after_the_first() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    verdicts = []

    for account in range(10, 15):
        message = make_message(content="raid raid raid", author_id=account, message_id=account)
        verdict = await _check(guard, message)
        verdicts.append(verdict)
        if verdict is None:
            guard.remember(message)  # (only what is passed on is remembered)

    assert verdicts == [None] + [Verdict("duplicate_other")] * 4


async def test_it_is_the_message_right_before_in_the_chat_that_counts_for_other_users() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    guard.remember(make_message(content="A", author_id=5))
    guard.remember(make_message(content="B", author_id=7))  # something else came in between

    assert await _check(guard, make_message(content="A", author_id=6)) is None
    assert await _check(guard, make_message(content="B", author_id=6)) == Verdict("duplicate_other")


async def test_the_message_of_the_same_user_is_told_apart_from_that_of_somebody_else() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    guard.remember(make_message(content="hi", author_id=5))

    assert await _check(guard, make_message(content="hi", author_id=5)) == Verdict("duplicate")
    assert await _check(guard, make_message(content="hi", author_id=6)) == Verdict("duplicate_other")


async def test_the_message_of_somebody_else_only_counts_for_a_short_time_but_the_own_one_for_longer() -> None:
    clock = ManualClock()
    guard = DuplicateGuard(clock=clock)
    guard.remember(make_message(content="gm", author_id=5))

    clock.advance(DUPLICATE_OTHER_USER_WINDOW_SECONDS - 1)
    assert await _check(guard, make_message(content="gm", author_id=6)) == Verdict("duplicate_other")

    clock.advance(1)
    assert await _check(guard, make_message(content="gm", author_id=6)) is None  # (two people may greet each other)
    assert await _check(guard, make_message(content="gm", author_id=5)) == Verdict("duplicate")  # (the same user may not)


async def test_the_same_message_after_a_while_is_no_duplicate() -> None:
    clock = ManualClock()
    guard = DuplicateGuard(clock=clock)
    guard.remember(make_message(content="gm"))

    clock.advance(DUPLICATE_WINDOW_SECONDS - 1)
    assert await _check(guard, make_message(content="gm")) == Verdict("duplicate")

    clock.advance(1)
    assert await _check(guard, make_message(content="gm")) is None


async def test_a_message_with_nothing_to_compare_never_is_a_duplicate_and_is_not_remembered() -> None:
    guard = DuplicateGuard(clock=ManualClock())
    guard.remember(make_message(content="  "))  # (nothing to remember)

    assert len(guard) == 0
    assert await _check(guard, make_message(content="  ")) is None
    guard.remember(make_message(content="hi"))
    assert await _check(guard, make_message(content="  ")) is None


async def test_a_guard_that_was_not_told_about_a_message_does_not_know_it() -> None:
    guard = DuplicateGuard(clock=ManualClock())

    assert await _check(guard, make_message(content="x")) is None
    assert await _check(guard, make_message(content="x", message_id=2)) is None  # (checking remembers nothing)


# noinspection PyUnresolvedReferences
def test_users_whose_time_ran_out_are_forgotten_from_time_to_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(duplicates_module, "COOLDOWN_PRUNE_EVERY", 3)
    clock = ManualClock()
    guard = DuplicateGuard(clock=clock)

    guard.remember(make_message(content="a", author_id=1))
    guard.remember(make_message(content="b", author_id=2))
    clock.advance(DUPLICATE_WINDOW_SECONDS + 1)
    assert len(guard) == 2

    guard.remember(make_message(content="c", author_id=3))  # the third remembering looks for old ones

    assert len(guard) == 1


def test_the_guard_comes_after_other_bots_commands_and_before_the_cooldown() -> None:
    assert PRIORITY_FOREIGN < PRIORITY_DUPLICATE < PRIORITY_COOLDOWN
