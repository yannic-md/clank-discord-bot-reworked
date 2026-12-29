import asyncio
import io
import logging
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from logging import Logger
from typing import Literal

from discord import Client, DiscordException, Member, Message, Status, User
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from features.global_chat.common.preferences import UserPreferences
from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    AUTHOR_AVATAR_PIXELS,
    STATUS_AVATAR_CACHE_SIZE,
    STATUS_AVATAR_EDGE_SOFTNESS,
    STATUS_AVATAR_FILENAME,
    STATUS_AVATAR_TIMEOUT_SECONDS,
    STATUS_BADGE_SIZE,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.message_flow.pipeline import Draft

logger: Logger = logging.getLogger("discord")

STATUS_COLOURS: dict[Status, tuple[int, int, int]] = {
    Status.online: (69, 163, 102),
    Status.idle: (255, 192, 78),
    Status.dnd: (218, 62, 68),
}
"""The states that get a badge, in the colours Discord uses for them. Who is offline - or invisible, which looks the same
- has none."""

SCALE: int = 4
"""The shapes are drawn this many times larger and shrunk, for smooth edges."""

# The measures of Discord's own pictures, in which an avatar is 32 units wide: the badge sits around (27, 27).
_AVATAR_UNITS: int = 32
_BADGE_CENTRE: float = 27.0
# Discord shows the small icon of an author line as a circle, which would cut a badge there in half: in the picture for it
# the badge sits far enough inwards (on the diagonal) to be inside that circle as a whole.
_ICON_BADGE_CENTRE: float = _AVATAR_UNITS / 2 + (_AVATAR_UNITS / 2 - STATUS_BADGE_SIZE / 2 - 0.25) / 2**0.5
_GAP_RADIUS: float = STATUS_BADGE_SIZE * 0.8  # cut out of the avatar around the badge (Discord: 8 for a badge 10 wide)


def _badged(status: Status | None) -> Status | None:
    """`status` if it is one that gets a badge, else `None`."""
    return status if status in STATUS_COLOURS else None


def _box(x: float, y: float, width: float, height: float, unit: float) -> tuple[float, float, float, float]:
    """The pixels of a rectangle given in units (`unit` pixels each), as Pillow wants them (the last pixel included)."""
    return x * unit, y * unit, (x + width) * unit - 1, (y + height) * unit - 1


def _circle(x: float, y: float, radius: float, unit: float) -> tuple[float, float, float, float]:
    """The pixels of a circle around (x, y), given in units."""
    return _box(x - radius, y - radius, 2 * radius, 2 * radius, unit)


@lru_cache(maxsize=3)
def _face_mask(badge_centre: float | None) -> Image.Image:
    """Where the avatar is seen: a circle whose edge fades out - with a bite taken out of it around `badge_centre`, if a
    badge sits there."""
    size: int = AUTHOR_AVATAR_PIXELS * SCALE
    unit: float = size / _AVATAR_UNITS
    mask: Image.Image = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    # the circle stays this far inside the picture, so that its edge has room to fade out
    room: float = 2 * STATUS_AVATAR_EDGE_SOFTNESS * _AVATAR_UNITS / AUTHOR_AVATAR_PIXELS
    draw.ellipse(_circle(_AVATAR_UNITS / 2, _AVATAR_UNITS / 2, _AVATAR_UNITS / 2 - room, unit), fill=255)
    if badge_centre is not None:
        draw.ellipse(_circle(badge_centre, badge_centre, _GAP_RADIUS, unit), fill=0)
    return mask.reduce(SCALE).filter(ImageFilter.GaussianBlur(STATUS_AVATAR_EDGE_SOFTNESS))


@lru_cache(maxsize=len(STATUS_COLOURS))
def _badge(status: Status) -> Image.Image:
    """The badge of a status, in the size it has on the picture. What is cut out of the dot is see-through."""
    pixels: int = round(AUTHOR_AVATAR_PIXELS * STATUS_BADGE_SIZE / _AVATAR_UNITS)
    unit: float = pixels * SCALE / 10  # its shapes are those of Discord's badge: 10 wide, the centre at (5, 5)
    mask: Image.Image = Image.new("L", (pixels * SCALE, pixels * SCALE), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse(_circle(5, 5, 5, unit), fill=255)
    if status is Status.idle:  # a crescent
        draw.ellipse(_circle(2.5, 2.5, 3.75, unit), fill=0)
    elif status is Status.dnd:  # a bar
        draw.rounded_rectangle(_box(1.25, 3.75, 7.5, 2.5, unit), radius=1.25 * unit, fill=0)

    badge: Image.Image = Image.new("RGBA", (pixels, pixels), STATUS_COLOURS[status])
    badge.putalpha(mask.reduce(SCALE))
    return badge


def draw_status_avatar(picture: bytes, status: Status | None, *, as_icon: bool = False) -> bytes:
    """`picture` (any image Pillow reads) cut to a circle, with the badge of `status` on it if it has one (see
    `STATUS_COLOURS`), as WebP bytes. `as_icon` keeps the whole badge inside the circle, for the places where Discord cuts
    a picture to one."""
    status = _badged(status)
    centre: float = _ICON_BADGE_CENTRE if as_icon else _BADGE_CENTRE
    size: tuple[int, int] = (AUTHOR_AVATAR_PIXELS, AUTHOR_AVATAR_PIXELS)

    with Image.open(io.BytesIO(picture)) as source:
        face: Image.Image = source.convert("RGBA")
    if face.size != size:
        face = face.resize(size, Image.Resampling.LANCZOS)
    # what is see-through in the picture itself stays so
    face.putalpha(ImageChops.multiply(face.getchannel("A"), _face_mask(None if status is None else centre)))
    if status is not None:
        badge: Image.Image = _badge(status)
        corner: int = round(AUTHOR_AVATAR_PIXELS * centre / _AVATAR_UNITS - badge.width / 2)
        face.alpha_composite(badge, (corner, corner))

    output: io.BytesIO = io.BytesIO()
    # method 2 (of 0 to 6) is much faster than the usual 4, above all for the soft edge, and hardly any larger
    face.save(output, format="WEBP", quality=90, method=2)
    return output.getvalue()


def _draw_both(picture: bytes, status: Status | None) -> tuple[bytes, bytes]:
    """`draw_status_avatar` in both shapes: beside a text and as an icon (without a status they are the same picture)."""
    beside: bytes = draw_status_avatar(picture, status)
    return beside, beside if status is None else draw_status_avatar(picture, status, as_icon=True)


@dataclass(frozen=True, slots=True)
class AuthorPicture:
    """The drawn picture of an author in its two shapes. Both have the same file name: a message carries one of them."""

    beside: OutgoingFile
    """For a place that shows the picture as it is (beside a text): the badge at the edge, as Discord has it."""
    icon: OutgoingFile
    """For the small round icon of an author line: the badge inside the circle."""


class StatusAvatars:
    """Build step that makes the picture of the author as the designs show it (and the source of it for the preview of the
    design): round with a soft edge, their status on it. The status needs the *Presences* intent; without it, for a user
    who switched it off and for one who is offline the picture has none."""

    def __init__(self, client: Client, preferences: UserPreferences) -> None:
        """Create it; the cache is empty."""
        self._client: Client = client
        self._preferences: UserPreferences = preferences
        self._cache: OrderedDict[tuple[str, Status | None], tuple[bytes, bytes]] = OrderedDict()

    async def step(self, message: Message, _config: GuildConfig, draft: Draft) -> None:
        """Add the picture of the author to the draft."""
        picture: AuthorPicture | None = await self.picture_of(message.author)
        if picture is not None:
            draft.status_avatar, draft.status_icon = picture.beside, picture.icon

    async def picture_of(self, author: Member | User) -> AuthorPicture | None:
        """The picture of a user, drawn for a message, or `None` if it cannot be made: then the plain one is shown."""
        status: Status | None = self._shown_status(author)

        # noinspection PyBroadException
        try:
            beside, icon = await asyncio.wait_for(self._picture(author, status), STATUS_AVATAR_TIMEOUT_SECONDS)
        except (DiscordException, TimeoutError, OSError) as error:
            logger.info("Could not make the picture of user %s: %s", author.id, type(error).__name__)
            return None
        except Exception:
            logger.exception("Could not make the picture of user %s", author.id)
            return None
        return AuthorPicture(OutgoingFile(STATUS_AVATAR_FILENAME, beside), OutgoingFile(STATUS_AVATAR_FILENAME, icon))

    def _shown_status(self, author: Member | User) -> Status | None:
        """The status that goes on the picture of a user, if any."""
        if not self._client.intents.presences or not self._preferences.wants_status_avatar(author.id):
            return None
        return _badged(getattr(author, "status", None))  # (who is no member of the server has none)

    async def _picture(self, author: Member | User, status: Status | None) -> tuple[bytes, bytes]:
        asset = author.display_avatar
        key: tuple[str, Status | None] = (asset.key, status)
        cached: tuple[bytes, bytes] | None = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        # WebP is a fraction of the PNG; only Discord's default avatars exist as nothing but PNG
        source_format: Literal["png", "webp"] = "png" if "/embed/avatars/" in asset.url else "webp"
        source: bytes = await asset.replace(size=AUTHOR_AVATAR_PIXELS, format=source_format).read()
        drawn: tuple[bytes, bytes] = await asyncio.to_thread(_draw_both, source, status)
        self._cache[key] = drawn
        self._cache.move_to_end(key)
        while len(self._cache) > STATUS_AVATAR_CACHE_SIZE:
            self._cache.popitem(last=False)
        return drawn
