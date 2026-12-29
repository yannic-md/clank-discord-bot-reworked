import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_FILE: Path = Path("assets/fonts/Inter.ttf")  # (from the folder the bot runs in, as `locales/` is)

SCALE: int = 2
"""The card is laid out in points and drawn with this many pixels for each."""
CARD_WIDTH: int = 640
CARD_HEIGHT: int = 262

_PORTRAIT: int = 128  # sides of the picture of the user (at `SCALE` as large as it is drawn for the chat: sharp)
_LEFT: int = 176  # where the text beside the picture begins
_RIGHT: int = CARD_WIDTH - 28
_EDGE: int = 24

_BACKGROUND: tuple[int, int, int] = (32, 36, 50)
_TRACK: tuple[int, int, int] = (58, 64, 86)
_TEXT: tuple[int, int, int] = (242, 243, 245)
_MUTED: tuple[int, int, int] = (160, 167, 186)
_READABLE_CONTRAST: float = 3.0  # of the chosen colour to the background (what WCAG asks of large text)
_SMALLEST_SIZE: int = 11  # a text that does not fit is made smaller, but no smaller than this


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


def _luminance(colour: tuple[int, int, int]) -> float:
    """How bright a colour looks (0 to 1), as the contrast of two colours is counted."""
    red, green, blue = (
        share / 12.92 if share <= 0.04045 else ((share + 0.055) / 1.055) ** 2.4 for share in (part / 255 for part in colour)
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def readable(colour: int) -> tuple[int, int, int]:
    """`colour` (`0xRRGGBB`) as it is drawn on the card: one too dark to be seen there is lightened until it can be."""
    chosen: tuple[int, int, int] = (colour >> 16 & 0xFF, colour >> 8 & 0xFF, colour & 0xFF)
    needed: float = _READABLE_CONTRAST * (_luminance(_BACKGROUND) + 0.05) - 0.05
    mixed: tuple[int, int, int] = chosen
    for step in range(1, 21):  # (towards white, which is always bright enough)
        if _luminance(mixed) >= needed:
            break
        red, green, blue = (part + round((255 - part) * step / 20) for part in chosen)
        mixed = red, green, blue
    return mixed


class _Canvas:
    """A card being drawn; all measures are in points."""

    def __init__(self) -> None:
        self.image: Image.Image = Image.new("RGBA", (CARD_WIDTH * SCALE, CARD_HEIGHT * SCALE), (0, 0, 0, 0))
        self._draw: ImageDraw.ImageDraw = ImageDraw.Draw(self.image)
        # (fonts are loaded for each card: cards are drawn in threads, which must not share them)
        self._fonts: dict[tuple[int, int], ImageFont.FreeTypeFont] = {}

    def _font(self, size: int, weight: int) -> ImageFont.FreeTypeFont:
        cached: ImageFont.FreeTypeFont | None = self._fonts.get((size, weight))
        if cached is not None:
            return cached
        font: ImageFont.FreeTypeFont = ImageFont.truetype(FONT_FILE, size * SCALE)
        font.set_variation_by_axes([min(max(size, 14), 32), weight])  # (optical size, weight)
        self._fonts[(size, weight)] = font
        return font

    def width_of(self, value: str, size: int, weight: int) -> float:
        return self._draw.textlength(value, font=self._font(size, weight)) / SCALE

    def fitted(self, value: str, size: int, weight: int, room: float) -> tuple[str, int]:
        """`value` and the size at which it fits into `room`: made smaller first, cut short if that is not enough."""
        while size > _SMALLEST_SIZE and self.width_of(value, size, weight) > room:
            size -= 1
        if self.width_of(value, size, weight) <= room:
            return value, size
        while len(value) > 1 and self.width_of(f"{value.rstrip()}…", size, weight) > room:
            value = value[:-1]
        return f"{value.rstrip()}…", size

    def box(self, x: float, y: float, width: float, height: float, fill: tuple[int, int, int], radius: float) -> None:
        corners: tuple[float, float, float, float] = (
            x * SCALE,
            y * SCALE,
            (x + width) * SCALE - 1,
            (y + height) * SCALE - 1,
        )
        self._draw.rounded_rectangle(corners, radius * SCALE, fill=fill)

    def line(self, y: float) -> None:
        self._draw.line((_EDGE * SCALE, y * SCALE, (CARD_WIDTH - _EDGE) * SCALE, y * SCALE), fill=_TRACK, width=SCALE)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: int,
        weight: int,
        colour: tuple[int, int, int],
        *,
        anchor: str = "la",
        room: float = CARD_WIDTH,
    ) -> float:
        """Draw `value`, made to fit into `room` (see `fitted`), and return how wide it came out."""
        value, size = self.fitted(value, size, weight, room)
        self._draw.text((x * SCALE, y * SCALE), value, font=self._font(size, weight), fill=colour, anchor=anchor)
        return self.width_of(value, size, weight)

    def portrait(self, picture: bytes | None) -> None:
        """The picture of the user; a plain circle if there is none."""
        x, y, side = _EDGE, 26, _PORTRAIT
        if picture is None:
            self.box(x, y, side, side, _TRACK, side / 2)
            return
        with Image.open(io.BytesIO(picture)) as source:
            face: Image.Image = source.convert("RGBA")
        if face.size != (side * SCALE, side * SCALE):
            face = face.resize((side * SCALE, side * SCALE), Image.Resampling.LANCZOS)
        self.image.alpha_composite(face, (x * SCALE, y * SCALE))


def draw_level_card(texts: CardTexts, share: float, colour: int, portrait: bytes | None) -> bytes:
    """The card as WebP bytes. `share` (0 to 1) is how much of the way to the next level is done, `colour` the accent of the
    bar, the rank and the place, `portrait` the picture of the user (any image Pillow reads)."""
    accent: tuple[int, int, int] = readable(colour)
    canvas: _Canvas = _Canvas()
    canvas.box(0, 0, CARD_WIDTH, CARD_HEIGHT, _BACKGROUND, 18)
    canvas.portrait(portrait)

    # the place in the leaderboard on the right, the level and the rank beside the picture
    canvas.text(_RIGHT, 26, texts.place_label, 16, 700, _MUTED, anchor="ra", room=200)
    place: float = canvas.text(_RIGHT, 44, texts.place, 54, 800, accent, anchor="ra", room=200)
    canvas.text(_LEFT, 26, texts.level_label, 16, 700, _MUTED, room=200)
    level: float = canvas.text(_LEFT - 2, 44, texts.level, 54, 800, _TEXT, room=130)

    pill: float = _LEFT + level + 14
    name, size = canvas.fitted(texts.rank, 16, 700, _RIGHT - place - 20 - pill - 24)
    rank: float = canvas.width_of(name, size, 700)
    canvas.box(pill, 65, rank + 24, 30, _TRACK, 15)
    canvas.text(pill + 12 + rank / 2, 80, name, size, 700, accent, anchor="mm")

    # the way to the next level
    reached: float = canvas.text(_RIGHT, 118, texts.progress, 17, 700, _TEXT, anchor="ra", room=200)
    canvas.text(_LEFT, 118, texts.remaining, 17, 500, _MUTED, room=_RIGHT - _LEFT - reached - 16)
    width: int = _RIGHT - _LEFT
    canvas.box(_LEFT, 146, width, 18, _TRACK, 9)
    if share > 0:
        canvas.box(_LEFT, 146, max(18.0, width * min(share, 1.0)), 18, accent, 9)

    canvas.line(188)
    column: float = (CARD_WIDTH - 2 * _EDGE) / len(texts.stats)
    for index, (value, label) in enumerate(texts.stats):
        middle: float = _EDGE + column * index + column / 2
        canvas.text(middle, 214, value, 26, 750, _TEXT, anchor="mm", room=column - 12)
        canvas.text(middle, 240, label, 16, 500, _MUTED, anchor="mm", room=column - 8)

    output: io.BytesIO = io.BytesIO()
    canvas.image.save(output, format="WEBP", lossless=True, method=3)  # (lossy would blur the text)
    return output.getvalue()
