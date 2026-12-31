import re
import unicodedata
from enum import StrEnum

from core.discord_api.limits import MAX_DISPLAY_NAME
from core.enums.language import SupportedLanguage
from features.global_chat.config import (
    NICKNAME_MIN_LENGTH,
    NICKNAME_RESERVED_PARTS,
    NICKNAME_RESERVED_WORDS,
    RANK_NAME_MAX_LENGTH,
)
from features.global_chat.levels.ranks import RANKS


class NicknameProblem(StrEnum):
    """Why a name cannot be chosen (now)."""

    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    CHARACTERS = "characters"
    NO_LETTER = "no_letter"
    FORBIDDEN = "forbidden"
    """Discord refuses it as the name of a message of a webhook."""
    ADDRESS = "address"
    RESERVED = "reserved"
    TAKEN = "taken"
    BLOCKED = "blocked"
    """A check of the name turned it down (see `UserPreferences.nickname_checks`)."""
    LOCKED = "locked"
    """The Global-Team set the nickname of the user."""
    WAIT = "wait"
    """The last change is not long enough ago."""


_PUNCTUATION: frozenset[str] = frozenset(" ._-'")
# characters that draw nothing although they count as letters or marks
_INVISIBLE: frozenset[str] = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0") | frozenset(
    chr(code) for first, end in ((0x180B, 0x1810), (0xFE00, 0xFE10), (0xE0100, 0xE01F0)) for code in range(first, end)
)
_MAX_MARKS: int = 3  # marks on one letter (some scripts need a few, a pile of them runs over other messages)
_SPACES: re.Pattern[str] = re.compile(r"\s+")
_SEPARATORS: re.Pattern[str] = re.compile(r"[ ._\-']+")
_ADDRESS: re.Pattern[str] = re.compile(
    r"www\.|[^\W_]\.(?:com|net|org|de|at|ch|eu|gg|io|me|tv|xyz|info|app|dev|ru|uk|us|ly|link|shop|site|online|store|live|"
    r"club|fun|gift|top)(?![^\W_])"
)
_FORBIDDEN_PARTS: tuple[str, ...] = ("discord", "clyde")
_FORBIDDEN_NAMES: frozenset[str] = frozenset({"everyone", "here"})
# letters of other scripts that look like a Latin one (Cyrillic, then Greek)
_LOOKALIKES: dict[int, int] = str.maketrans(
    "\u0430\u0432\u0435\u043a\u043c\u043d\u043e\u0440\u0441\u0442\u0443\u0445\u0456\u0458\u0455\u0501\u04cf"
    "\u03b1\u03b2\u03b5\u03b9\u03ba\u03bd\u03bf\u03c1\u03c4\u03c5\u03c7",
    "abekmhopctyxijsdlabeikvoptux",
)


def normalise_nickname(text: str) -> str:
    """`text` as it is stored: fancy letters as plain ones, one kind of apostrophe and no space too many."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text).replace("\u2019", "'")).strip()


def nickname_key(name: str) -> str:
    """`name` as it is compared: without the case and with letters that look Latin as Latin ones."""
    return normalise_nickname(name).casefold().translate(_LOOKALIKES)


def _has_other_characters(name: str) -> bool:
    marks: int = 0
    for position, character in enumerate(name):
        category: str = unicodedata.category(character)
        if category.startswith("M"):
            marks += 1
            if position == 0 or marks > _MAX_MARKS or character in _INVISIBLE:
                return True
            continue

        marks = 0
        if character in _PUNCTUATION:
            continue
        if not (category.startswith("L") or category == "Nd") or character in _INVISIBLE:
            return True
    return False


def refused_by_discord(name: str) -> bool:
    """Whether Discord takes `name` neither as that of a webhook nor of one of its messages."""
    key: str = nickname_key(name)
    return key in _FORBIDDEN_NAMES or any(part in key for part in _FORBIDDEN_PARTS)


def nickname_problem(name: str) -> NicknameProblem | None:
    """What keeps `name` (see `normalise_nickname`) from being a nickname, whoever chooses it; `None` if nothing does."""
    if len(name) < NICKNAME_MIN_LENGTH:
        return NicknameProblem.TOO_SHORT
    if len(name) > MAX_DISPLAY_NAME:
        return NicknameProblem.TOO_LONG
    if _has_other_characters(name):
        return NicknameProblem.CHARACTERS
    if not any(character.isalnum() for character in name):
        return NicknameProblem.NO_LETTER

    if refused_by_discord(name):
        return NicknameProblem.FORBIDDEN
    key: str = nickname_key(name)
    if _ADDRESS.search(key):
        return NicknameProblem.ADDRESS

    words: list[str] = _SEPARATORS.split(key)
    joined: str = "".join(words)
    if (
        any(part in joined for part in NICKNAME_RESERVED_PARTS)
        or joined in NICKNAME_RESERVED_WORDS
        or NICKNAME_RESERVED_WORDS.intersection(words)
    ):
        return NicknameProblem.RESERVED
    return None


def rank_name_problem(name: str) -> NicknameProblem | None:
    """What keeps `name` (see `normalise_nickname`) from being what somebody calls their rank; `None` if nothing does. The
    rules of a nickname hold, it has to be shorter, and it cannot be the name of one of the ranks."""
    if len(name) > RANK_NAME_MAX_LENGTH:
        return NicknameProblem.TOO_LONG
    problem: NicknameProblem | None = nickname_problem(name)
    if problem is not None:
        return problem
    key: str = nickname_key(name)
    if any(nickname_key(rank.title(language)) == key for rank in RANKS for language in SupportedLanguage):
        return NicknameProblem.RESERVED
    return None
