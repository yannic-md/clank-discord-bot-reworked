from dataclasses import dataclass

from features.global_chat.levels.canvas import (
    BACKGROUND,
    MUTED,
    RGB,
    TEXT,
    TEXT_CONTRAST,
    TRACK,
    Canvas,
    readable,
)

CARD_WIDTH: int = 640
CARD_HEIGHT: int = 262

_PORTRAIT: int = 128  # sides of the picture of the user (as it is drawn it is as large as for the chat: sharp)
_ICON: int = 22  # sides of the picture of the rank beside its name
_LEFT: int = 176  # where the text beside the picture begins
_RIGHT: int = CARD_WIDTH - 28
_EDGE: int = 24

_PILL: RGB = (21, 24, 35)  # behind the name of the rank: darker than the card, so a colour stands out


@dataclass(frozen=True, slots=True)
class CardTexts:
    """Everything the card says."""

    level_label: str
    level: str
    rank: str
    place_label: str
    place: str
    remaining: str
    progress: str
    stats: tuple[tuple[str, str], ...]
    """The columns at the bottom: a value and what it counts."""

    def spoken(self) -> str:
        """The card in words, for who cannot see it."""
        columns: list[str] = [f"{value} {label}" for value, label in self.stats]
        parts: list[str] = [
            f"{self.level_label} {self.level}",
            self.rank,
            f"{self.place_label} {self.place}",
            self.progress,
            self.remaining,
        ] + columns  # (joined, not unpacked: PyCharm gets the type of an unpacked list wrong)
        return " · ".join(parts)


def draw_level_card(texts: CardTexts, share: float, colour: int, portrait: bytes | None, icon: bytes | None = None) -> bytes:
    """The card as WebP bytes. `share` (0 to 1) is how much of the way to the next level is done, `colour` the accent of the
    bar, the rank and the place, `portrait` the picture of the user and `icon` the one of their rank (any image Pillow
    reads)."""
    accent: RGB = readable(colour)
    canvas: Canvas = Canvas(CARD_WIDTH, CARD_HEIGHT)
    canvas.box(0, 0, CARD_WIDTH, CARD_HEIGHT, BACKGROUND, 18)
    if portrait is None:  # (a plain circle stands for it)
        canvas.box(_EDGE, 26, _PORTRAIT, _PORTRAIT, TRACK, _PORTRAIT / 2)
    else:
        canvas.picture(portrait, _EDGE, 26, _PORTRAIT)

    # the place in the leaderboard on the right, the level and the rank beside the picture
    canvas.text(_RIGHT, 26, texts.place_label, 16, 700, MUTED, anchor="ra", room=200)
    place: float = canvas.text(_RIGHT, 44, texts.place, 54, 800, accent, anchor="ra", room=200)
    canvas.text(_LEFT, 26, texts.level_label, 16, 700, MUTED, room=200)
    level: float = canvas.text(_LEFT - 2, 44, texts.level, 54, 800, TEXT, room=130)

    pill: float = _LEFT + level + 14
    beside: int = 0 if icon is None else _ICON  # (what the picture of the rank takes of the pill)
    name, size = canvas.fitted(texts.rank, 16, 700, _RIGHT - place - 20 - pill - 24 - beside)
    rank: float = canvas.width_of(name, size, 700)
    canvas.box(pill, 65, rank + beside + 24, 30, _PILL, 15)
    if icon is not None:
        canvas.picture(icon, pill + 6, 80 - _ICON / 2, _ICON)
    named: RGB = readable(colour, _PILL, TEXT_CONTRAST)  # (small text: it needs more contrast)
    canvas.text(pill + 12 + beside + rank / 2, 80, name, size, 700, named, anchor="mm", room=CARD_WIDTH)

    # the way to the next level
    reached: float = canvas.text(_RIGHT, 118, texts.progress, 17, 700, TEXT, anchor="ra", room=200)
    canvas.text(_LEFT, 118, texts.remaining, 17, 500, MUTED, room=_RIGHT - _LEFT - reached - 16)
    width: int = _RIGHT - _LEFT
    canvas.box(_LEFT, 146, width, 18, TRACK, 9)
    if share > 0:
        canvas.box(_LEFT, 146, max(18.0, width * min(share, 1.0)), 18, accent, 9)

    canvas.path([(_EDGE, 188), (CARD_WIDTH - _EDGE, 188)], TRACK, 1)
    column: float = (CARD_WIDTH - 2 * _EDGE) / len(texts.stats)
    for index, (value, label) in enumerate(texts.stats):
        middle: float = _EDGE + column * index + column / 2
        canvas.text(middle, 214, value, 26, 750, TEXT, anchor="mm", room=column - 12)
        canvas.text(middle, 240, label, 16, 500, MUTED, anchor="mm", room=column - 8)

    return canvas.as_webp()
