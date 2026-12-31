import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from features.global_chat.levels.canvas import FONT_FILE, SCALE, Canvas, readable
from features.global_chat.levels.card import CARD_HEIGHT, CARD_WIDTH, CardTexts, draw_level_card

ACCENT: int = 0x7AA0CD
RGB = tuple[int, int, int]
TEXTS = CardTexts(
    "LEVEL",
    "7",
    "Chatter",
    "PLATZ",
    "#3",
    "noch 90 XP bis Level 8",
    "16 / 106 XP",
    (("1.016", "XP gesamt"), ("42", "Nachrichten"), ("3 Level", "bis zum nächsten Rang")),
)


def _drawn(texts: CardTexts = TEXTS, share: float = 0.5, colour: int = ACCENT, portrait: bytes | None = None) -> Image.Image:
    with Image.open(io.BytesIO(draw_level_card(texts, share, colour, portrait))) as image:
        assert image.format == "WEBP" and image.size == (CARD_WIDTH * SCALE, CARD_HEIGHT * SCALE)
        return image.convert("RGBA")


def _at(image: Image.Image, x: float, y: float) -> RGB:
    """The colour at a point of the card."""
    pixel = image.getpixel((int(x * SCALE), int(y * SCALE)))
    assert isinstance(pixel, tuple)
    return int(pixel[0]), int(pixel[1]), int(pixel[2])


def _bar(image: Image.Image, share: float) -> RGB:
    """The colour of the progress bar at `share` of its way."""
    return _at(image, 176 + (CARD_WIDTH - 28 - 176) * share, 155)


@pytest.mark.parametrize("share", [0.0, 0.5, 1.0, 1.7])
def test_the_bar_is_filled_by_the_share(share: float) -> None:
    image = _drawn(share=share)

    accent, empty = readable(ACCENT), (58, 64, 86)
    assert _bar(image, 0.02) == (accent if share > 0 else empty)
    assert _bar(image, 0.45) == (accent if share >= 0.5 else empty)
    assert _bar(image, 0.95) == (accent if share >= 1 else empty)


def test_a_tiny_share_is_still_seen() -> None:
    assert _bar(_drawn(share=0.001), 0.01) == readable(ACCENT)


@pytest.mark.parametrize("side", [64, 256])
def test_the_picture_of_the_user_is_on_the_card(side: int) -> None:
    output = io.BytesIO()
    Image.new("RGB", (side, side), (200, 10, 20)).save(output, format="PNG")

    assert _at(_drawn(portrait=output.getvalue()), 24 + 64, 26 + 64) == (200, 10, 20)


def test_the_picture_of_the_rank_stands_beside_its_name() -> None:
    output = io.BytesIO()
    Image.new("RGB", (128, 128), (200, 10, 20)).save(output, format="PNG")

    def red_points(image: Image.Image) -> int:
        """How many points of the row through the name of the rank have the colour of its picture."""
        return sum(_at(image, x, 80) == (200, 10, 20) for x in range(176, 420))

    with Image.open(io.BytesIO(draw_level_card(TEXTS, 0.5, ACCENT, None, output.getvalue()))) as drawn:
        assert red_points(drawn.convert("RGBA")) == 22  # as wide as the picture is drawn
    assert red_points(_drawn()) == 0


def test_without_a_picture_there_is_a_plain_circle() -> None:
    image = _drawn()

    assert _at(image, 24 + 64, 26 + 64) == (58, 64, 86)
    assert _at(image, 24 + 3, 26 + 3) == (32, 36, 50)  # (round: the corner of its square is the background)


@pytest.mark.parametrize("colour", [0x000000, 0x353B48, 0xFFFFFF])
def test_the_name_of_the_rank_can_be_read_on_what_is_behind_it(colour: int) -> None:
    behind: RGB = (21, 24, 35)
    shown = readable(colour, behind, 4.5)

    def brightness(rgb: RGB) -> float:
        parts = (part / 255 for part in rgb)
        red, green, blue = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    assert (brightness(shown) + 0.05) / (brightness(behind) + 0.05) >= 4.5
    with Image.open(io.BytesIO(draw_level_card(TEXTS, 0.5, colour, None))) as drawn:
        image = drawn.convert("RGBA")
    assert any(_at(image, x / 2, 80) == shown for x in range(2 * 190, 2 * 420))  # the name is drawn in that colour
    assert any(_at(image, x / 2, 68) == behind for x in range(2 * 190, 2 * 420))  # ... on the darker ground


@pytest.mark.parametrize("colour", [0x000000, 0x10101A, 0x0000FF, 0x7AA0CD, 0xFFFFFF])
def test_a_colour_is_drawn_so_that_it_can_be_seen(colour: int) -> None:
    shown = readable(colour)

    def brightness(rgb: RGB) -> float:
        parts = (part / 255 for part in rgb)
        red, green, blue = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    assert (brightness(shown) + 0.05) / (brightness((32, 36, 50)) + 0.05) >= 3
    if colour in (0x7AA0CD, 0xFFFFFF):  # bright enough: as chosen
        assert shown == (colour >> 16, colour >> 8 & 0xFF, colour & 0xFF)


def _glyph(font: ImageFont.FreeTypeFont, letter: str) -> bytes:
    """The pixels of one letter as the font draws it."""
    image = Image.new("L", (64, 64), 0)
    ImageDraw.Draw(image).text((0, 0), letter, font=font, fill=255)
    return image.tobytes()


def test_the_font_has_the_german_letters() -> None:
    font = ImageFont.truetype(FONT_FILE, 32)
    missing = _glyph(font, "\U0010fffd")

    assert all(_glyph(font, letter) != missing for letter in "äöüÄÖÜß–…#")


def test_a_text_without_room_gets_smaller_and_then_shorter() -> None:
    canvas = Canvas(CARD_WIDTH, CARD_HEIGHT)
    width = canvas.width_of("Rangname", 16, 700)

    assert canvas.fitted("Rangname", 16, 700, width) == ("Rangname", 16)
    value, size = canvas.fitted("Rangname", 16, 700, width - 6)
    assert value == "Rangname" and size < 16
    value, size = canvas.fitted("Ein sehr langer Name eines Rangs", 16, 700, 60)
    assert value.endswith("…") and size == 11 and canvas.width_of(value, size, 700) <= 60


def test_the_card_can_be_said_in_words() -> None:
    assert TEXTS.spoken() == (
        "LEVEL 7 · Chatter · PLATZ #3 · 16 / 106 XP · noch 90 XP bis Level 8 · 1.016 XP gesamt · 42 Nachrichten"
        " · 3 Level bis zum nächsten Rang"
    )
