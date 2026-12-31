import pytest

from features.global_chat.common.nicknames import (
    NicknameProblem,
    nickname_key,
    nickname_problem,
    normalise_nickname,
    rank_name_problem,
)


@pytest.mark.parametrize(
    "name",
    [
        "Anna",
        "Al",
        "Anna B.",
        "Jean-Luc O'Neil",
        "Jürgen_2",
        "Мария",
        "山田太郎",
        "नमस्ते",
        "Mr.Smith",
        "Badminton",
        "Adminton",
        "Everyone Else",
        "x" * 32,
    ],
)
def test_an_ordinary_name_can_be_a_nickname(name: str) -> None:
    assert nickname_problem(normalise_nickname(name)) is None


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("a", NicknameProblem.TOO_SHORT),
        ("   ", NicknameProblem.TOO_SHORT),
        ("x" * 33, NicknameProblem.TOO_LONG),
        ("Anna<@1>", NicknameProblem.CHARACTERS),
        ("Anna`", NicknameProblem.CHARACTERS),
        ("**Anna**", NicknameProblem.CHARACTERS),
        ("Anna 😀", NicknameProblem.CHARACTERS),
        ("An\u200bna", NicknameProblem.CHARACTERS),  # (a zero width space)
        ("An\u3164na", NicknameProblem.CHARACTERS),  # (a letter that draws nothing)
        ("An\u202ena", NicknameProblem.CHARACTERS),  # (turns the text around)
        ("\u0338Anna", NicknameProblem.CHARACTERS),  # (a mark on nothing)
        ("Anna" + "\u0316" * 4, NicknameProblem.CHARACTERS),  # (a pile of marks)
        ("Ann\u034fa", NicknameProblem.CHARACTERS),  # (a mark nobody sees)
        ("_-_", NicknameProblem.NO_LETTER),
        ("MyDiscord", NicknameProblem.FORBIDDEN),
        ("D\u0456scord", NicknameProblem.FORBIDDEN),  # (with a Cyrillic i)
        ("Clyde99", NicknameProblem.FORBIDDEN),
        ("everyone", NicknameProblem.FORBIDDEN),
        ("Here", NicknameProblem.FORBIDDEN),
        ("example.com", NicknameProblem.ADDRESS),
        ("www.anna", NicknameProblem.ADDRESS),
        ("Anna.de", NicknameProblem.ADDRESS),
        ("Admin", NicknameProblem.RESERVED),
        ("\u0410dmin", NicknameProblem.RESERVED),  # (with a Cyrillic A)
        ("A.d.m.i.n", NicknameProblem.RESERVED),
        ("Admin Anna", NicknameProblem.RESERVED),
        ("Moderator", NicknameProblem.RESERVED),
        ("System", NicknameProblem.RESERVED),
        ("Global-Team", NicknameProblem.RESERVED),
        ("Global Chat", NicknameProblem.RESERVED),
        ("Clank Support", NicknameProblem.RESERVED),
    ],
)
def test_a_name_that_cannot_be_a_nickname_says_why(name: str, problem: NicknameProblem) -> None:
    assert nickname_problem(normalise_nickname(name)) is problem


def test_a_name_is_stored_in_one_way() -> None:
    assert normalise_nickname("  Anna \t\n B  ") == "Anna B"
    assert normalise_nickname("\U0001d538\U0001d55f\U0001d55f\U0001d552") == "Anna"  # (letters of a fancy font)
    assert normalise_nickname("O\u2019Neil") == "O'Neil"


@pytest.mark.parametrize("other", ["ANNA", "anna", " Anna ", "\u0410nna"])
def test_names_that_look_the_same_are_the_same(other: str) -> None:
    assert nickname_key(other) == nickname_key("Anna")


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("Kaffeekönig", None),
        ("x" * 20, None),
        ("x" * 21, NicknameProblem.TOO_LONG),
        ("A", NicknameProblem.TOO_SHORT),
        ("**fett**", NicknameProblem.CHARACTERS),
        ("discord fan", NicknameProblem.FORBIDDEN),
        ("Global Team", NicknameProblem.RESERVED),
        ("Mythos", NicknameProblem.RESERVED),  # (nobody passes for another rank, in any language)
        ("legend", NicknameProblem.RESERVED),
    ],
)
def test_the_name_of_a_rank_follows_the_rules_of_a_nickname_and_is_no_rank(
    name: str, problem: NicknameProblem | None
) -> None:
    assert rank_name_problem(normalise_nickname(name)) is problem
