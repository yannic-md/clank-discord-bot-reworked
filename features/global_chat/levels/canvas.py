import io
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_FILE: Path = Path("assets/fonts/Inter.ttf")  # (from the folder the bot runs in, as `locales/` is)

SCALE: int = 2
"""A picture is laid out in points and drawn with this many pixels for each."""

RGB = tuple[int, int, int]

BACKGROUND: RGB = (32, 36, 50)
TRACK: RGB = (58, 64, 86)  # of a bar or a line that is not filled
TEXT: RGB = (242, 243, 245)
MUTED: RGB = (160, 167, 186)
READABLE_CONTRAST: float = 3.0  # of the chosen colour to the background (what WCAG asks of large text)
TEXT_CONTRAST: float = 4.5  # of small text to what is behind it (what WCAG asks of normal text)
_SMALLEST_SIZE: int = 11  # a text that does not fit is made smaller, but no smaller than this


def _luminance(colour: RGB) -> float:
    """How bright a colour looks (0 to 1), as the contrast of two colours is counted."""
    red, green, blue = (
        share / 12.92 if share <= 0.04045 else ((share + 0.055) / 1.055) ** 2.4 for share in (part / 255 for part in colour)
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def readable(colour: int, on: RGB = BACKGROUND, contrast: float = READABLE_CONTRAST) -> RGB:
    """`colour` (`0xRRGGBB`) as it is drawn `on` something of a picture: one too dark to be seen there is lightened until it
    can be (`contrast` to what is behind it)."""
    chosen: RGB = (colour >> 16 & 0xFF, colour >> 8 & 0xFF, colour & 0xFF)
    needed: float = contrast * (_luminance(on) + 0.05) - 0.05
    mixed: RGB = chosen
    for step in range(1, 21):  # (towards white, which is always bright enough)
        if _luminance(mixed) >= needed:
            break
        red, green, blue = (part + round((255 - part) * step / 20) for part in chosen)
        mixed = red, green, blue
    return mixed


class Canvas:
    """A picture being drawn; all measures are in points."""

    def __init__(self, width: int, height: int) -> None:
        """An empty (see-through) picture of `width` by `height`."""
        self.image: Image.Image = Image.new("RGBA", (width * SCALE, height * SCALE), (0, 0, 0, 0))
        self._draw: ImageDraw.ImageDraw = ImageDraw.Draw(self.image)
        # (fonts are loaded for each picture: pictures are drawn in threads, which must not share them)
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
        """How wide `value` comes out."""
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

    def box(self, x: float, y: float, width: float, height: float, fill: RGB, radius: float) -> None:
        """A filled rectangle with round corners."""
        corners: tuple[float, float, float, float] = (
            x * SCALE,
            y * SCALE,
            (x + width) * SCALE - 1,
            (y + height) * SCALE - 1,
        )
        self._draw.rounded_rectangle(corners, radius * SCALE, fill=fill)

    def circle(self, x: float, y: float, radius: float, fill: RGB, *, outline: RGB | None = None, width: int = 0) -> None:
        """A filled circle around (`x`, `y`), with a ring of `width` if it has an `outline`."""
        corners: tuple[float, float, float, float] = (
            (x - radius) * SCALE,
            (y - radius) * SCALE,
            (x + radius) * SCALE,
            (y + radius) * SCALE,
        )
        self._draw.ellipse(corners, fill=fill, outline=outline, width=width * SCALE)

    def path(self, points: Sequence[tuple[float, float]], colour: RGB, width: int) -> None:
        """A line through `points`."""
        scaled: list[tuple[float, float]] = [(x * SCALE, y * SCALE) for x, y in points]
        self._draw.line(scaled, fill=colour, width=width * SCALE, joint="curve")

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: int,
        weight: int,
        colour: RGB,
        *,
        room: float,
        anchor: str = "la",
    ) -> float:
        """Draw `value`, made to fit into `room` (see `fitted`), and return how wide it came out."""
        value, size = self.fitted(value, size, weight, room)
        self._draw.text((x * SCALE, y * SCALE), value, font=self._font(size, weight), fill=colour, anchor=anchor)
        return self.width_of(value, size, weight)

    def picture(self, data: bytes, x: float, y: float, side: int, *, opacity: int = 100) -> None:
        """Draw `data` (any image Pillow reads) as a square with sides of `side`; `opacity` in percent."""
        with Image.open(io.BytesIO(data)) as source:
            drawn: Image.Image = source.convert("RGBA")
        if drawn.size != (side * SCALE, side * SCALE):
            drawn = drawn.resize((side * SCALE, side * SCALE), Image.Resampling.LANCZOS)
        if opacity < 100:
            drawn.putalpha(drawn.getchannel("A").point(lambda value: value * opacity // 100))
        self.image.alpha_composite(drawn, (round(x * SCALE), round(y * SCALE)))

    def as_webp(self) -> bytes:
        """The picture as WebP bytes."""
        output: io.BytesIO = io.BytesIO()
        self.image.save(output, format="WEBP", lossless=True, method=3)  # (lossy would blur the text)
        return output.getvalue()
