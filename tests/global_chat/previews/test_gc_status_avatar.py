import asyncio
import io
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import DiscordException, Status
from PIL import Image

from core.db.repositories.global_chat.user_repository import UserSettings
from features.global_chat.common import preferences as preferences_module
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.config import AUTHOR_AVATAR_PIXELS, STATUS_BADGE_SIZE
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.previews import status_avatar as avatar_module
from features.global_chat.previews.status_avatar import STATUS_COLOURS, StatusAvatars, draw_status_avatar

SOURCE_COLOUR = (10, 20, 200)


def _picture() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (64, 64), SOURCE_COLOUR).save(output, format="PNG")
    return output.getvalue()


def _author(
    status: Status | None = Status.online, *, user_id: int = 5, key: str = "hash", read: AsyncMock | None = None
) -> Any:
    asset = MagicMock(key=key, url=f"https://cdn.discordapp.com/avatars/{user_id}/{key}.png?size=1024")
    asset.replace.return_value = MagicMock(read=read or AsyncMock(return_value=_picture()))
    author = SimpleNamespace(id=user_id, display_avatar=asset)
    if status is not None:
        author.status = status
    return author


def _avatars(*, presences: bool = True) -> StatusAvatars:
    client = MagicMock()
    client.intents.presences = presences
    return StatusAvatars(client, UserPreferences())


def _read_count(author: Any) -> int:
    return author.display_avatar.replace.return_value.read.await_count


Point = tuple[float, float]


def _pixels(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "WEBP" and image.size == (AUTHOR_AVATAR_PIXELS, AUTHOR_AVATAR_PIXELS)
        return image.convert("RGBA")


def _at(pixels: Image.Image, point: Point) -> tuple[int, ...]:
    """The pixel at a point given in the units of Discord's own pictures (an avatar is 32 wide)."""
    unit = AUTHOR_AVATAR_PIXELS / 32
    pixel = pixels.getpixel((int(point[0] * unit), int(point[1] * unit)))
    assert isinstance(pixel, tuple)
    return pixel


def _alpha(pixels: Image.Image, position: tuple[int, int]) -> int:
    pixel = pixels.getpixel(position)
    assert isinstance(pixel, tuple)
    return int(pixel[3])


def _has_colour(pixel: tuple[int, ...], colour: tuple[int, int, int]) -> bool:
    return pixel[3] == 255 and all(abs(got - wanted) <= 16 for got, wanted in zip(pixel[:3], colour, strict=True))


def _in_badge(point: Point) -> Point:
    """A point of the badge (10 wide, like Discord's) as a point of the picture."""
    x, y = (27 + (value - 5) * STATUS_BADGE_SIZE / 10 for value in point)
    return x, y


# for every status: points of the badge that are see-through and points that have its colour
BADGES: list[tuple[Status, list[Point], list[Point]]] = [
    (Status.online, [], [(5, 5), (5, 1), (9, 5)]),  # a dot
    (Status.idle, [(2.5, 2.5), (4, 4)], [(7, 7), (5, 9)]),  # a crescent
    (Status.dnd, [(5, 5), (3, 5), (7, 5)], [(5, 2), (5, 8)]),  # a bar
    (Status.offline, [(5, 5), (6, 6)], [(5, 1), (9, 5)]),  # a hollow ring
]


@pytest.mark.parametrize(("status", "holes", "coloured"), BADGES, ids=[status.name for status, _, _ in BADGES])
def test_the_round_picture_has_the_badge_of_the_status_at_the_bottom_right(
    status: Status, holes: list[Point], coloured: list[Point]
) -> None:
    pixels = _pixels(draw_status_avatar(_picture(), status))

    assert _at(pixels, (0, 0))[3] == 0  # the corners are see-through
    assert _has_colour(_at(pixels, (16, 16)), SOURCE_COLOUR)
    assert _has_colour(_at(pixels, (16, 4)), SOURCE_COLOUR)  # the picture itself goes to the edge: there is no ring
    assert _at(pixels, (27 - STATUS_BADGE_SIZE * 0.65, 27))[3] == 0  # the gap between the picture and the badge
    assert all(_at(pixels, _in_badge(point))[3] == 0 for point in holes)
    assert all(_has_colour(_at(pixels, _in_badge(point)), STATUS_COLOURS[status]) for point in coloured)


def test_without_a_status_the_picture_is_the_whole_circle() -> None:
    pixels = _pixels(draw_status_avatar(_picture(), None))

    assert _at(pixels, (0, 0))[3] == 0  # the corners are see-through
    for point in [(16, 16), (27 - STATUS_BADGE_SIZE * 0.65, 27), (25, 25)]:  # no badge and no gap for one
        assert _has_colour(_at(pixels, point), SOURCE_COLOUR)


@pytest.mark.parametrize("status", [Status.online, None])
def test_the_round_edge_fades_out(status: Status | None) -> None:
    pixels = _pixels(draw_status_avatar(_picture(), status))

    middle = AUTHOR_AVATAR_PIXELS // 2
    inwards = [_alpha(pixels, (x, middle)) for x in range(AUTHOR_AVATAR_PIXELS // 8)]  # from the left edge on
    assert inwards[0] < 16 and inwards[-1] == 255 and inwards == sorted(inwards)
    assert sum(16 <= alpha < 240 for alpha in inwards) >= 3  # not from nothing to all of it at once


def _badge_pixels(data: bytes, status: Status) -> tuple[int, int]:
    """How many pixels have the colour of `status`: inside the circle Discord cuts an icon to, and outside of it."""
    pixels, centre = _pixels(data), AUTHOR_AVATAR_PIXELS / 2
    inside = outside = 0
    for x in range(AUTHOR_AVATAR_PIXELS):
        for y in range(AUTHOR_AVATAR_PIXELS):
            pixel = pixels.getpixel((x, y))
            assert isinstance(pixel, tuple)
            if _has_colour(pixel, STATUS_COLOURS[status]):
                if (x + 0.5 - centre) ** 2 + (y + 0.5 - centre) ** 2 <= centre**2:
                    inside += 1
                else:
                    outside += 1
    return inside, outside


@pytest.mark.parametrize("status", list(STATUS_COLOURS))
def test_the_icon_keeps_the_whole_badge_inside_the_circle_discord_cuts_it_to(status: Status) -> None:
    inside, outside = _badge_pixels(draw_status_avatar(_picture(), status, as_icon=True), status)
    beside = sum(_badge_pixels(draw_status_avatar(_picture(), status), status))

    assert outside == 0 and inside >= beside * 0.95  # all of the badge
    assert _badge_pixels(draw_status_avatar(_picture(), status), status)[1] > 0  # (the other shape reaches further out)


def test_what_is_see_through_in_an_avatar_stays_so() -> None:
    avatar = Image.new("RGBA", (AUTHOR_AVATAR_PIXELS, AUTHOR_AVATAR_PIXELS), (*SOURCE_COLOUR, 255))
    avatar.paste((0, 0, 0, 0), (0, 0, AUTHOR_AVATAR_PIXELS // 2, AUTHOR_AVATAR_PIXELS))
    output = io.BytesIO()
    avatar.save(output, format="PNG")

    pixels = _pixels(draw_status_avatar(output.getvalue(), Status.online))

    assert _at(pixels, (8, 16))[3] == 0
    assert _has_colour(_at(pixels, (24, 12)), SOURCE_COLOUR)


def test_a_status_discord_does_not_have_a_colour_for_looks_offline() -> None:
    assert draw_status_avatar(_picture(), Status.invisible) == draw_status_avatar(_picture(), Status.offline)


async def test_the_picture_of_a_user_is_made_once_per_picture_and_status() -> None:
    avatars = _avatars()
    author = _author()

    first = await avatars.picture_of(author)
    again = await avatars.picture_of(author)

    assert first == again
    assert first is not None  # (after the comparison: PyCharm gives first the type of again there)
    assert first.beside.filename == first.icon.filename == "avatar.webp"
    assert first.beside.data != first.icon.data  # the badge sits elsewhere
    assert _read_count(author) == 1
    author.display_avatar.replace.assert_called_with(size=AUTHOR_AVATAR_PIXELS, format="webp")

    author.status = Status.dnd
    assert await avatars.picture_of(author) != first
    assert _read_count(author) == 2


async def test_a_default_avatar_is_downloaded_as_the_png_it_only_exists_as() -> None:
    author = _author(key="0")
    author.display_avatar.url = "https://cdn.discordapp.com/embed/avatars/0.png"

    assert await _avatars().picture_of(author) is not None

    author.display_avatar.replace.assert_called_with(size=AUTHOR_AVATAR_PIXELS, format="png")


async def test_an_invisible_user_shows_as_offline() -> None:
    avatars = _avatars()

    invisible = await avatars.picture_of(_author(Status.invisible))
    offline = await avatars.picture_of(_author(Status.offline))

    assert invisible == offline


async def test_the_cache_of_pictures_does_not_grow_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avatar_module, "STATUS_AVATAR_CACHE_SIZE", 1)
    avatars = _avatars()
    first, second = _author(key="a"), _author(key="b")

    await avatars.picture_of(first)
    await avatars.picture_of(second)
    await avatars.picture_of(first)

    assert _read_count(first) == 2  # it had to give way to the second one


@pytest.mark.parametrize("reason", ["no_intent", "opted_out", "no_presence"])
async def test_without_presence_or_wish_the_picture_has_no_status_on_it(reason: str) -> None:
    avatars = _avatars(presences=reason != "no_intent")
    author = _author(None if reason == "no_presence" else Status.online)
    if reason == "opted_out":
        avatars._preferences.settings = {5: UserSettings(5, status_avatar=False)}

    picture = await avatars.picture_of(author)

    assert picture is not None and picture.beside.data == picture.icon.data == draw_status_avatar(_picture(), None)


@pytest.mark.parametrize(
    ("error", "level"),
    [(DiscordException("gone"), logging.INFO), (OSError("broken picture"), logging.INFO), (ValueError("?"), logging.ERROR)],
)
async def test_a_picture_that_cannot_be_made_leaves_the_plain_one(
    error: Exception, level: int, caplog: pytest.LogCaptureFixture
) -> None:
    avatars = _avatars()

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await avatars.picture_of(_author(read=AsyncMock(side_effect=error))) is None

    assert [record.levelno for record in caplog.records] == [level]


async def test_a_picture_that_takes_too_long_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avatar_module, "STATUS_AVATAR_TIMEOUT_SECONDS", 0.01)

    async def forever() -> bytes:
        await asyncio.Event().wait()
        return b""

    assert await _avatars().picture_of(_author(read=AsyncMock(side_effect=forever))) is None


async def test_the_step_puts_the_picture_of_the_author_into_the_draft() -> None:
    avatars = _avatars()
    draft = Draft("text")

    await avatars.step(MagicMock(author=_author()), MagicMock(), draft)

    assert draft.status_avatar is not None and draft.status_icon is not None


async def test_who_switched_the_status_off_is_read_from_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    opted_out = [UserSettings(7, status_avatar=False), UserSettings(8, status_avatar=False)]
    monkeypatch.setattr(preferences_module, "list_user_settings", AsyncMock(return_value=opted_out))
    preferences = UserPreferences()
    assert preferences.wants_status_avatar(7)  # (nothing loaded: everybody has it)

    await preferences.load()

    assert not preferences.wants_status_avatar(7) and preferences.wants_status_avatar(9)
