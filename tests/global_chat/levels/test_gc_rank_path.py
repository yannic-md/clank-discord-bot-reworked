import io

from PIL import Image

from features.global_chat.levels.canvas import BACKGROUND, SCALE, TRACK, readable
from features.global_chat.levels.rank_path import PATH_HEIGHT, PATH_WIDTH, PathStep, draw_rank_path

RGB = tuple[int, int, int]
ICON: RGB = (255, 0, 0)
COLOUR: int = 0x2ECC71
OWN: int = 2


def _icon() -> bytes:
    """A plain red picture standing for the one of a rank."""
    output = io.BytesIO()
    Image.new("RGB", (128, 128), ICON).save(output, format="PNG")
    return output.getvalue()


def _drawn(*, own: int = OWN, icon: bytes | None = None) -> Image.Image:
    steps = [PathStep(f"Rang {place}", f"Level {place}", COLOUR, icon) for place in range(9)]
    return Image.open(io.BytesIO(draw_rank_path(steps, own))).convert("RGB")


def _spot(place: int) -> tuple[int, int]:
    """The middle of a rank in points: five in the upper row, four leading back below."""
    return (64 + place * 128, 46) if place < 5 else (576 - (place - 5) * 128, 164)


def _pixel(image: Image.Image, x: float, y: float) -> RGB:
    value = image.getpixel((round(x * SCALE), round(y * SCALE)))
    assert isinstance(value, tuple)
    return value[0], value[1], value[2]


def _close(colour: RGB, expected: RGB) -> bool:
    return all(abs(part - wanted) <= 4 for part, wanted in zip(colour, expected, strict=True))


def test_the_picture_is_a_webp_of_its_size() -> None:
    picture = Image.open(io.BytesIO(draw_rank_path([PathStep("A", "1", COLOUR, None)], 0)))

    assert picture.format == "WEBP" and picture.size == (PATH_WIDTH * SCALE, PATH_HEIGHT * SCALE)


def test_the_ranks_one_has_are_shown_in_full_and_the_others_faintly() -> None:
    image = _drawn(icon=_icon())

    faint = (121, 22, 30)  # (40 percent of the picture on the background)
    assert [_close(_pixel(image, *_spot(place)), ICON) for place in range(9)] == [place <= OWN for place in range(9)]
    assert all(_close(_pixel(image, *_spot(place)), faint) for place in range(OWN + 1, 9))


def test_the_way_is_coloured_up_to_the_own_rank_and_turns_into_the_lower_row() -> None:
    image = _drawn()

    between = [_pixel(image, _spot(place)[0] + 64, 46) for place in range(4)]
    assert between == [readable(COLOUR), readable(COLOUR), TRACK, TRACK]
    assert _pixel(image, 624, 105) == TRACK  # the way down on the right
    assert [_pixel(image, _spot(place)[0] - 64, 164) for place in range(5, 8)] == [TRACK] * 3
    assert _pixel(_drawn(own=8), 624, 105) == readable(COLOUR)


def test_only_the_own_rank_has_a_ring() -> None:
    image = _drawn()

    x, y = _spot(OWN)
    assert _close(_pixel(image, x + 28.5, y), readable(COLOUR))
    other, _ = _spot(OWN - 1)
    assert _pixel(image, other + 25.5, y - 12) == BACKGROUND


def test_a_circle_stands_for_a_picture_that_could_not_be_had() -> None:
    image = _drawn()

    assert _pixel(image, *_spot(0)) == readable(COLOUR)
    assert _pixel(image, *_spot(8)) == TRACK
