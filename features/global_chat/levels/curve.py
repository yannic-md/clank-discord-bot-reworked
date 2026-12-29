from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate

from features.global_chat.config import MAX_LEVEL, XP_CURVE_BASE, XP_CURVE_LINEAR, XP_CURVE_SQUARE


def xp_for_next_level(level: int) -> int:
    """The experience it takes from `level` to the one after it."""
    return round(XP_CURVE_BASE + XP_CURVE_LINEAR * level + XP_CURVE_SQUARE * level * level)


_LEVEL_STARTS: tuple[int, ...] = tuple(accumulate((xp_for_next_level(level) for level in range(1, MAX_LEVEL)), initial=0))
"""The experience at which the levels 1, 2, ... `MAX_LEVEL` begin."""


def total_xp_for(level: int) -> int:
    """The experience a user needs to reach `level` (1 to `MAX_LEVEL`)."""
    return _LEVEL_STARTS[level - 1]


def level_for(xp: int) -> int:
    """The level of a user with `xp` experience: 1 to `MAX_LEVEL`."""
    return max(1, bisect_right(_LEVEL_STARTS, xp))


@dataclass(frozen=True, slots=True)
class LevelProgress:
    """Where a user stands in their level."""

    level: int
    into_level: int
    """The experience since the level began."""
    needed: int | None
    """The experience the whole level takes, `None` for the last level (there is no next one)."""


def progress_of(xp: int) -> LevelProgress:
    """Where a user with `xp` experience stands."""
    level: int = level_for(xp)
    if level >= MAX_LEVEL:
        return LevelProgress(level, 0, None)
    return LevelProgress(level, max(0, xp - total_xp_for(level)), xp_for_next_level(level))
