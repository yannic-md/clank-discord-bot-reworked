from collections.abc import Sequence
from dataclasses import dataclass

from features.global_chat.levels.canvas import BACKGROUND, MUTED, RGB, TEXT_CONTRAST, TRACK, Canvas, readable

PATH_WIDTH: int = 640
PATH_HEIGHT: int = 236

_COLUMNS: int = 5  # ranks in the upper row; the way turns at its end and leads back below
_CELL: int = PATH_WIDTH // _COLUMNS
_ROWS: tuple[int, int] = (46, 164)  # the middle of the pictures of the upper and of the lower row
_TURN: int = PATH_WIDTH - 16  # where the way goes down, past the names
_ICON: int = 46  # sides of the picture of a rank ...
_OWN_ICON: int = 52  # ... and of the own one
_FAINT: int = 40  # percent: how much is seen of the picture of a rank one does not have yet
_DIM: RGB = (112, 118, 138)  # its texts


@dataclass(frozen=True, slots=True)
class PathStep:
    """One rank on the way."""

    name: str
    level: str
    colour: int
    icon: bytes | None
    """Its picture; a circle of its colour stands for it if it could not be had."""


def _spot(index: int) -> tuple[int, int]:
    """The middle of the picture of the rank at `index`."""
    if index < _COLUMNS:
        return _CELL // 2 + index * _CELL, _ROWS[0]
    return PATH_WIDTH - _CELL // 2 - (index - _COLUMNS) * _CELL, _ROWS[1]


def _way(start: int, end: int) -> Sequence[tuple[float, float]]:
    """The points of the way from one rank to the next: straight, or around the turn."""
    x1, y1 = _spot(start)
    x2, y2 = _spot(end)
    return [(x1, y1), (x2, y2)] if y1 == y2 else [(x1, y1), (_TURN, y1), (_TURN, y2), (x2, y2)]


def draw_rank_path(steps: Sequence[PathStep], own: int) -> bytes:
    """The picture as WebP bytes. `steps` are the ranks, the lowest first (at most two rows of them), `own` is the place of
    the rank of the one looking: up to it they are reached."""
    canvas: Canvas = Canvas(PATH_WIDTH, PATH_HEIGHT)
    canvas.box(0, 0, PATH_WIDTH, PATH_HEIGHT, BACKGROUND, 14)
    done: RGB = readable(steps[own].colour)
    for index in range(len(steps) - 1):
        canvas.path(_way(index, index + 1), done if index < own else TRACK, 4)

    for index, step in enumerate(steps):
        x, y = _spot(index)
        reached: bool = index <= own
        side: int = _OWN_ICON if index == own else _ICON
        ring: RGB | None = readable(step.colour) if index == own else None
        canvas.circle(x, y, side / 2 + 4, BACKGROUND, outline=ring, width=3 if ring else 0)  # (the way ends before it)
        if step.icon is None:
            canvas.circle(x, y, side / 2, readable(step.colour) if reached else TRACK)
        else:
            canvas.picture(step.icon, x - side / 2, y - side / 2, side, opacity=100 if reached else _FAINT)
        name: RGB = readable(step.colour, BACKGROUND, TEXT_CONTRAST) if reached else _DIM
        canvas.text(x, y + 41, step.name, 14, 750, name, anchor="mm", room=_CELL - 16)
        canvas.text(x, y + 58, step.level, 11, 500, MUTED if reached else _DIM, anchor="mm", room=_CELL - 16)

    return canvas.as_webp()
