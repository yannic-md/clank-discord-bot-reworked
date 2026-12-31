from dataclasses import dataclass
from datetime import timedelta

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import (
    LEVEL_CARD_COLOUR_LEVEL,
    MESSAGE_COLOUR_LEVEL,
    NICKNAME_CHANGE_WAIT_DAYS,
    RANK_NAME_LEVEL,
)


@dataclass(frozen=True, slots=True)
class Rank:
    """One rank: it begins at `level` and lasts until the next one does."""

    key: str
    """The name of its text in `global_chat.ranks.names`."""
    level: int
    emoji: str
    colour: int
    """The bar at the side of the messages of its members and the accent of their level card."""
    icon_url: str
    """Its picture: above a message of the classic design and on the level card."""
    cooldown_factor: float = 1.0
    """How much of the cooldown between two messages is left (0.85 = 15 % shorter)."""
    nickname_wait: timedelta = timedelta(days=NICKNAME_CHANGE_WAIT_DAYS)
    """How long a member waits between two nicknames."""
    premium_days: int = 0
    """Days of Premium the rank gives once there is a Premium."""
    planned: tuple[str, ...] = ()
    """What else #34 promises for the rank and is not built yet (names of texts in `global_chat.ranks.perks`). The page of
    the ranks shows it like the rest; one that gets built moves out of here."""

    def title(self, language: SupportedLanguage) -> str:
        """The name of the rank."""
        return translate(language, f"global_chat.ranks.names.{self.key}")


_SHORTER: float = 0.85  # from Regular on ...
_SHORTEST: float = 0.7  # ... and from Elite on
_THREE_DAYS: timedelta = timedelta(days=3)
_ONE_DAY: timedelta = timedelta(days=1)

# TODO(premium): there is no Premium yet. Once there is, a rank gives it once when it is reached (`premium_days`).
# TODO(badges, #35): Master may pin five badges instead of three, Mythic gets a badge of its own.
# TODO(ranks, #50): the Global-Team can give a user another rank than the one of their level.
RANKS: tuple[Rank, ...] = (
    Rank("newcomer", 1, "🌱", 0x95A5A6, "https://i.imgur.com/6kDYukb.png"),
    Rank("chatter", 10, "💬", 0x2ECC71, "https://i.imgur.com/b1rciKe.png"),
    Rank("regular", 25, "⭐", 0x3498DB, "https://i.imgur.com/daGWW0z.png", _SHORTER, _THREE_DAYS),
    Rank("veteran", 50, "🛡️", 0x9B59B6, "https://i.imgur.com/DPnC5uy.png", _SHORTER, _THREE_DAYS),
    Rank("elite", 80, "💎", 0x00BCD4, "https://i.imgur.com/P4quO6H.png", _SHORTEST, _ONE_DAY, premium_days=3),
    Rank(
        "master",
        120,
        "🔥",
        0xE67E22,
        "https://i.imgur.com/CoQwfAy.png",
        _SHORTEST,
        _ONE_DAY,
        premium_days=7,
        planned=("badges",),
    ),
    Rank(
        "champion",
        160,
        "🏆",
        0xF1C40F,
        "https://i.imgur.com/9RbO2zR.png",
        _SHORTEST,
        _ONE_DAY,
        premium_days=14,
        planned=("early",),
    ),
    Rank("legend", 200, "👑", 0xE74C3C, "https://i.imgur.com/grsrjKx.png", _SHORTEST, _ONE_DAY),
    Rank(
        "mythic",
        250,
        "🌌",
        0xBE3A8C,
        "https://i.imgur.com/WRRzQK0.png",
        _SHORTEST,
        _ONE_DAY,
        premium_days=30,
        planned=("own_badge",),
    ),
)
"""Every rank, the lowest first."""


def rank_of(level: int) -> Rank:
    """The rank of somebody of `level`."""
    return next((rank for rank in reversed(RANKS) if level >= rank.level), RANKS[0])


def next_rank(level: int) -> Rank | None:
    """The rank above the one of `level`, `None` if there is none."""
    return next((rank for rank in RANKS if rank.level > level), None)


def begins_a_rank(level: int) -> bool:
    """Whether a rank begins at `level`: who reaches it has a new one."""
    return rank_of(level).level == level


def may_colour_card(level: int) -> bool:
    """Whether somebody of `level` has the rank that lets them choose the colour of their level card."""
    return level >= LEVEL_CARD_COLOUR_LEVEL


def may_colour_messages(level: int) -> bool:
    """Whether somebody of `level` has the rank that lets them choose the colour of the bar of their messages."""
    return level >= MESSAGE_COLOUR_LEVEL


def may_name_rank(level: int) -> bool:
    """Whether somebody of `level` has the rank that lets them give their rank a name of their own."""
    return level >= RANK_NAME_LEVEL


def rank_name_of(level: int, chosen: str | None, language: SupportedLanguage) -> str:
    """What the rank of somebody of `level` is called where it is shown as theirs: the name they `chosen` if their rank
    (still) lets them, else the one of the rank."""
    return chosen if chosen is not None and may_name_rank(level) else rank_of(level).title(language)


def card_colour(level: int, chosen: int | None) -> int:
    """The accent of the level card of somebody of `level`: the one they `chosen` if their rank (still) lets them, else the
    one of their rank."""
    return chosen if chosen is not None and may_colour_card(level) else rank_of(level).colour


def bar_colour(level: int, chosen: int | None) -> int:
    """The colour of the bar beside a message of somebody of `level`: the one they `chosen` if their rank (still) lets them,
    else the one of their rank."""
    return chosen if chosen is not None and may_colour_messages(level) else rank_of(level).colour
