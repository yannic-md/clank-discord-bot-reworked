import asyncio
import logging
import mimetypes
from collections.abc import Sequence
from dataclasses import dataclass
from logging import Logger

from discord import Attachment, Forbidden, HTTPException, Message, NotFound

from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    MEDIA_DOWNLOAD_TIMEOUT_SECONDS,
    MEDIA_MAX_BYTES,
    MEDIA_MAX_FILES,
    MEDIA_MAX_TOTAL_BYTES,
    SPOILER_PREFIX,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.safety.guards import Verdict

logger: Logger = logging.getLogger("discord")

# What may be sent: images and videos. The type is told by the first bytes of the file (the
# "signature"), never by its name or by what the sender claims - a program renamed to .png is none of the following.
IMAGE_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/avif": "avif",
}
VIDEO_TYPES: dict[str, str] = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}
ALLOWED_TYPES: dict[str, str] = {**IMAGE_TYPES, **VIDEO_TYPES}


AVIF_BRANDS: tuple[bytes, ...] = (b"avif", b"avis")  # a still picture / a sequence (animated)
FTYP_MAX_BYTES: int = 256  # how much of the `ftyp` box is read to find its brands


def is_avif(data: bytes) -> bool:
    """Whether a file of the MP4 family (it starts with an `ftyp` box) is an AVIF picture: AVIF names itself as the major
    brand or among the compatible brands (some encoders write `mif1` first), a video of the same family names neither."""
    size: int = int.from_bytes(data[:4], "big")
    end: int = min(size, len(data), FTYP_MAX_BYTES)
    brands: list[bytes] = [data[8:12], *(data[start : start + 4] for start in range(16, end, 4))]
    return any(brand in AVIF_BRANDS for brand in brands)


def detect_type(data: bytes) -> str | None:
    """The media type of a file by its signature, or `None` if it is none of `ALLOWED_TYPES`."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    if data[4:8] == b"ftyp":
        if is_avif(data):
            return "image/avif"
        return "video/quicktime" if data[8:12] == b"qt  " else "video/mp4"
    return None


def declared_family(content_type: str | None, filename: str) -> str | None:
    """`image` or `video` as far as the sender's claim (the content type, else the file name) says; else `None`."""
    claimed: str | None = (content_type or mimetypes.guess_type(filename)[0] or "").split(";")[0].strip().lower() or None
    if claimed is None:
        return None
    return claimed.split("/")[0]


@dataclass(frozen=True, slots=True)
class MediaProblem:
    """Why a message is turned down for its attachments."""

    hint_key: str
    variables: dict[str, object]


class MediaCollector:
    """Build step that takes the attachments of a message.

    Discord's own address of an attachment is signed and belongs to the message that is deleted after it was passed on, so
    the files are downloaded once and uploaded again with every copy (Discord signs those anew whenever a message is shown).
    Only images and videos are taken - checked by their signature, their size and their number; anything else
    is turned down with a hint.
    """

    def __init__(
        self,
        *,
        max_bytes: int = MEDIA_MAX_BYTES,
        max_total_bytes: int = MEDIA_MAX_TOTAL_BYTES,
        timeout: float = MEDIA_DOWNLOAD_TIMEOUT_SECONDS,
    ) -> None:
        """Create it; the defaults are the limits of `features.global_chat.config`."""
        self._max_bytes: int = max_bytes
        self._max_total_bytes: int = max_total_bytes
        self._timeout: float = timeout

    def _screen(self, attachments: list[Attachment]) -> MediaProblem | None:
        """What can be seen of the attachments before downloading any of them: their number, type and size."""
        if len(attachments) > MEDIA_MAX_FILES:
            return MediaProblem("media_count", {"limit": MEDIA_MAX_FILES})

        total: int = 0
        for attachment in attachments:
            if declared_family(attachment.content_type, attachment.filename) not in ("image", "video"):
                return MediaProblem("media_type", {})
            if attachment.size > self._max_bytes:
                return MediaProblem("media_size", {"limit": self._max_bytes // (1024 * 1024)})
            total += attachment.size

        if total > self._max_total_bytes:
            return MediaProblem("media_size", {"limit": self._max_total_bytes // (1024 * 1024)})
        return None

    async def step(self, message: Message, _config: GuildConfig, draft: Draft) -> None:
        """Download the attachments and add them to the draft - or reject the message if one of them is not allowed."""
        attachments: list[Attachment] = list(message.attachments)
        if not attachments:
            return

        problem: MediaProblem | None = self._screen(attachments)
        if problem is None:
            try:
                downloads = await asyncio.wait_for(
                    asyncio.gather(*(self._download(item) for item in attachments)), self._timeout
                )
            except TimeoutError, NotFound, Forbidden, HTTPException:
                problem = MediaProblem("media_failed", {})
            else:
                problem = self._accept(attachments, downloads, draft)

        if problem is not None:
            draft.rejection = Verdict(problem.hint_key, problem.variables)

    @staticmethod
    async def _download(attachment: Attachment) -> bytes:
        return await attachment.read()

    def _accept(self, attachments: list[Attachment], downloads: Sequence[bytes], draft: Draft) -> MediaProblem | None:
        """Check the downloaded files against what they claim to be and add them to the draft."""
        files: list[OutgoingFile] = []
        metadata: list[dict[str, object]] = []
        for number, (attachment, data) in enumerate(zip(attachments, downloads, strict=True), start=1):
            detected: str | None = detect_type(data)
            family: str | None = declared_family(attachment.content_type, attachment.filename)
            if detected is None or detected.split("/")[0] != family or len(data) > self._max_bytes:
                return MediaProblem(
                    "media_type" if detected is None or detected.split("/")[0] != family else "media_size", {}
                )

            extension: str = ALLOWED_TYPES[detected]
            spoiler: bool = attachment.is_spoiler()
            name: str = f"{SPOILER_PREFIX if spoiler else ''}media-{number}.{extension}"
            files.append(OutgoingFile(name, data, attachment.description))
            metadata.append(
                {"kind": "file", "filename": name, "url": attachment.url, "content_type": detected, "size": len(data)}
            )

        draft.files.extend(files)
        draft.attachments.extend(metadata)
        return None
