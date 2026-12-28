import asyncio
import io
from dataclasses import dataclass, field
from enum import StrEnum

from discord import Attachment, HTTPException
from PIL import Image, ImageOps

from core.discord_api.limits import MAX_WEBHOOK_USERNAME
from features.global_chat.common.nicknames import refused_by_discord
from features.global_chat.config import WEBHOOK_AVATAR_PIXELS
from features.global_chat.previews.media import detect_type
from features.misc.builder.media_check import IMAGE_MAX_BYTES

_PICTURE_TYPES: frozenset[str] = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
_MAX_SOURCE_PIXELS: int = 6000 * 6000  # a picture that is larger is not opened (it would take too much memory)


class IdentityProblem(StrEnum):
    """Why a name or a picture cannot be used."""

    NAME_TOO_LONG = "name_too_long"
    NAME_FORBIDDEN = "name_forbidden"
    NOT_A_PICTURE = "not_a_picture"
    PICTURE_TOO_LARGE = "picture_too_large"
    REFUSED = "refused"
    """Discord did not take the change."""


@dataclass(frozen=True, slots=True)
class WebhookIdentity:
    """What a server chose for the webhook of its chat; `None` stands for that of the bot."""

    name: str | None = None
    avatar: bytes | None = field(default=None, repr=False)


def name_problem(name: str) -> IdentityProblem | None:
    """Why a webhook cannot be called `name` (without spaces too many), `None` if it can."""
    if len(name) > MAX_WEBHOOK_USERNAME:
        return IdentityProblem.NAME_TOO_LONG
    if refused_by_discord(name):
        return IdentityProblem.NAME_FORBIDDEN
    return None


def avatar_png(data: bytes) -> bytes:
    """The picture in `data` as the small square PNG a webhook gets (the middle of it, of a moving one the first frame).

    Raises:
        OSError: `data` is no picture that can be read.
        ValueError: The picture has more pixels than are opened.
    """
    with Image.open(io.BytesIO(data)) as source:
        if source.width * source.height > _MAX_SOURCE_PIXELS:
            raise ValueError("too many pixels")
        square: Image.Image = ImageOps.fit(
            source.convert("RGBA"), (WEBHOOK_AVATAR_PIXELS, WEBHOOK_AVATAR_PIXELS), Image.Resampling.LANCZOS
        )

    written = io.BytesIO()
    square.save(written, "PNG")
    return written.getvalue()


async def read_avatar(upload: Attachment) -> bytes | IdentityProblem:
    """The picture of an upload as `avatar_png` makes it, or why it cannot be used."""
    if upload.size > IMAGE_MAX_BYTES:
        return IdentityProblem.PICTURE_TOO_LARGE
    try:
        data: bytes = await upload.read()
        if detect_type(data) not in _PICTURE_TYPES:
            return IdentityProblem.NOT_A_PICTURE
        return await asyncio.to_thread(avatar_png, data)
    except HTTPException, OSError, ValueError, Image.DecompressionBombError:
        return IdentityProblem.NOT_A_PICTURE
