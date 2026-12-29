from features.global_chat.config import LEVEL_CARD_COLOUR_LEVEL, RANK_LEVELS


def next_rank_level(level: int) -> int | None:
    """From which level on the rank above the one of `level` begins, `None` if there is none."""
    return next((start for start in RANK_LEVELS if start > level), None)


def may_colour_card(level: int) -> bool:
    """Whether somebody of `level` has the rank that lets them choose the colour of their level card."""
    return level >= LEVEL_CARD_COLOUR_LEVEL
