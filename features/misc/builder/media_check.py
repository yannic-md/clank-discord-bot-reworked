import asyncio
import logging
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, replace
from logging import Logger
from urllib.parse import urljoin

import aiohttp
from discord import Attachment, HTTPException, Interaction, TextStyle
from discord.ui import TextInput

from core.discord_api.limits import MAX_EMBED_URL
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.previews.media import detect_type
from features.global_chat.previews.pages import SafeResolver, is_fetchable
from features.misc.builder.container.validation import is_valid_media_attachment
from features.misc.builder.discord_errors import INVALID_FORM_BODY, rejection_problems
from features.misc.builder.responses import was_deferred
from features.misc.builder.validation import is_valid_image_attachment, is_valid_url

logger: Logger = logging.getLogger("discord")

MEGABYTE: int = 1024 * 1024
IMAGE_MAX_BYTES: int = 10 * MEGABYTE
"""The most an image may weigh (Discord's own proxy gives up on much more than that)."""
VIDEO_MAX_BYTES: int = 50 * MEGABYTE
"""The most a video of a media gallery may weigh."""
HEAD_BYTES: int = 4096
"""How much of a file is read to tell what it is - the signatures are all in the first few dozen bytes."""
MAX_REDIRECTS: int = 3
CHECK_TIMEOUT_SECONDS: float = 10.0
"""How long the check of one link may take, all redirects included."""
MAX_LINKS_LENGTH: int = 4000
"""What a field for several links takes (the limit of a text field of a modal)."""

_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_GENERIC_TYPES: frozenset[str] = frozenset({"application/octet-stream", "binary/octet-stream"})
"""Types that say nothing about the file (a server that does not know it): the first bytes decide alone."""
_BMP_HEADER_SIZES: frozenset[int] = frozenset({12, 40, 52, 56, 64, 108, 124})
"""The sizes of the info header that follows the file header of a BMP picture."""
_HEADERS: dict[str, str] = {
    "Range": f"bytes=0-{HEAD_BYTES - 1}",
    "Accept": "image/*,video/*;q=0.9,*/*;q=0.5",
    "Accept-Encoding": "identity",  # (the first bytes of the file itself, not of a compressed copy)
    "User-Agent": "Mozilla/5.0 (compatible; ClankMediaCheck/1.0)",  # (some sites do not answer a client with no name)
}
_ERROR_KEYS_BY_STATUS: dict[int, str] = {
    404: "not_found",
    410: "not_found",
    401: "forbidden",
    403: "forbidden",
    416: "empty",
}


class MediaCheckError(Exception):
    """Why a picture is not taken. It carries its own text, in the language of whoever has to read it."""

    def __init__(self, key: str, **variables: object) -> None:
        """`key` is the entry of `builder.media_check.errors` that tells it; `variables` fill its blanks."""
        super().__init__(key)
        self.key: str = key
        self.variables: dict[str, object] = variables
        self.where: str = ""
        """Which of the pictures it is about ("Thumbnail", "Entry 2") - empty if there is only one."""

    def located(self, where: str) -> MediaCheckError:
        """The same error, told to be about the picture `where`."""
        found: MediaCheckError = MediaCheckError(self.key, **self.variables)
        found.where = f"{where}: " if where else ""
        return found

    def text(self, language: SupportedLanguage) -> str:
        """The message for the user."""
        return translate(language, f"builder.media_check.errors.{self.key}", None, where=self.where, **self.variables)


@dataclass(frozen=True, slots=True)
class MediaHead:
    """What a request for the start of a file brought: its first bytes, and what is known of the file as a whole."""

    data: bytes
    size: int | None = None
    """The size of the whole file, if the server (or Discord, for an upload) says."""
    content_type: str | None = None
    """What the server claims the file is."""


@dataclass(frozen=True, slots=True)
class MediaPick:
    """What somebody gave one slot: uploads or links (never both - `screen_media` sees to that), maybe none."""

    uploads: tuple[Attachment, ...] = ()
    links: tuple[str, ...] = ()
    allow_video: bool = False
    slot: str = ""
    """The name of the slot, to tell which one of several a problem is about."""

    @property
    def count(self) -> int:
        """How many pictures were given."""
        return len(self.uploads) + len(self.links)

    @property
    def empty(self) -> bool:
        """Whether nothing was given."""
        return self.count == 0


def _is_bmp(data: bytes) -> bool:
    """Whether `data` starts like a BMP picture: the file header (`BM`, the size, two reserved fields that are zero, the
    offset of the pixels) and the size of the header behind it, which is one of the few that exist."""
    return (
        len(data) >= 18
        and data[:2] == b"BM"
        and data[6:10] == b"\x00\x00\x00\x00"
        and int.from_bytes(data[14:18], "little") in _BMP_HEADER_SIZES
    )


def detect_media_type(data: bytes) -> str | None:
    """The media type of a file by its first bytes - an image (PNG, JPEG, GIF, WebP, AVIF, BMP) or a video (MP4, MOV, WebM) -
    or `None` if it is none of them."""
    detected: str | None = detect_type(data)
    if detected is None and _is_bmp(data):
        return "image/bmp"
    return detected


def _claimed_family(content_type: str | None) -> str | None:
    """`image`, `video`, ... as far as the sender's claim says; `None` if there is none or it says nothing."""
    claimed: str = (content_type or "").split(";")[0].strip().lower()
    if not claimed or claimed in _GENERIC_TYPES:
        return None
    return claimed.split("/")[0]


def _refusal_for_kind(allow_video: bool) -> str:
    """The key of the error for a file that is not what the slot takes."""
    return "not_media" if allow_video else "not_image"


def judge(head: MediaHead, *, allow_video: bool) -> str:
    """Whether the start of a file is that of a picture (or video, if `allow_video`) of an allowed type and size.

    Returns:
        str: The media type, as the first bytes tell it.

    Raises:
        MediaCheckError: If the file is empty, none of the allowed types, a video where only images are taken, claimed to be
            something else than it is, or too large.
    """
    if not head.data:
        raise MediaCheckError("empty")

    detected: str | None = detect_media_type(head.data)
    if detected is None:
        raise MediaCheckError(_refusal_for_kind(allow_video))

    family: str = detected.split("/")[0]
    if family == "video" and not allow_video:
        raise MediaCheckError("video_not_allowed")

    claimed: str | None = _claimed_family(head.content_type)
    if claimed is not None and claimed != family:
        raise MediaCheckError(_refusal_for_kind(allow_video))

    limit: int = VIDEO_MAX_BYTES if family == "video" else IMAGE_MAX_BYTES
    if head.size is not None and head.size > limit:
        raise MediaCheckError("too_large", limit=limit // MEGABYTE)
    return detected


def _failure(error: Exception) -> MediaCheckError:
    """The `MediaCheckError` that tells what went wrong when a link was requested."""
    if isinstance(error, TimeoutError):
        return MediaCheckError("timeout")
    if isinstance(error, aiohttp.ClientSSLError):
        return MediaCheckError("ssl_error")
    if isinstance(error, aiohttp.ClientPayloadError):
        return MediaCheckError("broken")
    if isinstance(error, aiohttp.InvalidURL):
        return MediaCheckError("invalid_url")
    if isinstance(error, aiohttp.ClientError | OSError):
        return MediaCheckError("unreachable")
    return MediaCheckError("invalid_url")  # (what is left is a `ValueError`: an address no request can be made with)


def _total_size(response: aiohttp.ClientResponse) -> int | None:
    """How large the whole file is, as the response says: from `Content-Range` (a part was sent) or else `Content-Length`."""
    if response.status == 206:
        total: str = response.headers.get("Content-Range", "").rpartition("/")[2]
    else:
        total = response.headers.get("Content-Length", "")
    return int(total) if total.isdecimal() else None


async def _read_head(response: aiohttp.ClientResponse) -> MediaHead:
    """The start of the file `response` brings; the rest of it is never read (leaving the response closes the connection)."""
    if response.status not in (200, 206):
        key: str = _ERROR_KEYS_BY_STATUS.get(response.status, "http_error")
        raise MediaCheckError(key, status=response.status)

    try:
        data: bytes = await response.content.readexactly(HEAD_BYTES)
    except asyncio.IncompleteReadError as error:  # (the file is shorter than that: this is all of it)
        data = error.partial
    return MediaHead(data, _total_size(response), response.headers.get("Content-Type"))


async def read_head(session: aiohttp.ClientSession, url: str) -> MediaHead:
    """Request the start of the file at `url`, following a few redirects (every address on the way is checked again).

    Raises:
        MediaCheckError: If the address may not be requested, nothing can be fetched there, or it takes too long.
    """
    current: str = url
    for _ in range(MAX_REDIRECTS + 1):
        if not is_fetchable(current):
            raise MediaCheckError("url_not_allowed")

        try:
            async with session.get(current, allow_redirects=False, headers=_HEADERS) as response:
                location: str | None = response.headers.get("Location")
                if response.status in _REDIRECT_STATUSES and location:
                    current = urljoin(current, location)
                    continue
                return await _read_head(response)
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as error:
            raise _failure(error) from error
    raise MediaCheckError("redirects")


async def fetch_head(url: str) -> MediaHead:
    """The start of the file at `url` - fetched in a session that only reaches public addresses and sends no cookies."""
    connector: aiohttp.TCPConnector = aiohttp.TCPConnector(resolver=SafeResolver(), limit=4, limit_per_host=2)
    timeout: aiohttp.ClientTimeout = aiohttp.ClientTimeout(total=CHECK_TIMEOUT_SECONDS, sock_connect=4.0, sock_read=5.0)
    async with aiohttp.ClientSession(connector=connector, timeout=timeout, trust_env=False) as session:
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
                return await read_head(session, url)
        except TimeoutError as error:  # (all of the redirects together took too long)
            raise MediaCheckError("timeout") from error


def screen_media(
    uploads: Sequence[Attachment], links: str, *, allow_video: bool = False, limit: int = 1, slot: str = ""
) -> MediaPick:
    """Take what somebody gave a slot and refuse what can be seen without a request.

    Args:
        uploads: The files that were uploaded.
        links: The text of the field for links: one link per line (blank lines do not count).
        allow_video: Whether videos are taken as well (the media gallery) - else only images.
        limit: How many pictures the slot takes (uploads or links).
        slot: The name of the slot, told in the message if there are several slots.

    Returns:
        MediaPick: What was given (`empty` if nothing was).

    Raises:
        MediaCheckError: If uploads AND links were given, or too many, a file is of the wrong kind or too large, or a link is
            no link a request may be made with.
    """
    given: tuple[str, ...] = tuple(line.strip() for line in links.splitlines() if line.strip())
    if uploads and given:
        raise MediaCheckError("both").located(slot)

    pick: MediaPick = MediaPick(tuple(uploads), given, allow_video, slot)
    if pick.count > limit:
        raise MediaCheckError("too_many", max=limit).located(slot)

    for number, attachment in enumerate(pick.uploads, start=1):
        _screen_upload(attachment, allow_video=allow_video, where=_where(pick, number))
    for number, link in enumerate(pick.links, start=1):
        _screen_link(link, where=_where(pick, number))
    return pick


def _where(pick: MediaPick, number: int) -> str:
    """Which picture of a slot a problem is about: its number, if there are several (the slot's name stays in front)."""
    parts: list[str] = [pick.slot] if pick.slot else []
    if pick.count > 1:
        parts.append(f"#{number}")
    return " ".join(parts)


def _screen_upload(attachment: Attachment, *, allow_video: bool, where: str) -> None:
    """What the name and the claimed type of an upload and its size say - the bytes are looked at by `verify_media`."""
    check = is_valid_media_attachment if allow_video else is_valid_image_attachment
    if not check(attachment):
        raise MediaCheckError(_refusal_for_kind(allow_video)).located(where)

    limit: int = VIDEO_MAX_BYTES if allow_video else IMAGE_MAX_BYTES
    if attachment.size > limit:
        raise MediaCheckError("too_large", limit=limit // MEGABYTE).located(where)


def _screen_link(link: str, *, where: str) -> None:
    """Whether a request may be made to `link` at all."""
    if not is_valid_url(link) or len(link) > MAX_EMBED_URL:
        raise MediaCheckError("invalid_url").located(where)
    if not is_fetchable(link):
        raise MediaCheckError("url_not_allowed").located(where)


async def _verified(check: Awaitable[str], where: str) -> str | MediaCheckError:
    """The outcome of one check: the address that was looked at - or, whatever goes wrong, a `MediaCheckError` that says
    which picture it is about (returned, so that the other checks run to their end all the same)."""
    # noinspection PyBroadException
    try:
        return await check
    except MediaCheckError as failure:
        return failure.located(where)
    except Exception:  # (a check must end in a message for the user, whatever it ran into)
        logger.exception("Checking a picture of a builder failed unexpectedly")
        return MediaCheckError("failed").located(where)


async def _verify_upload(attachment: Attachment, *, allow_video: bool) -> str:
    """Look at the first bytes of an upload (and hold its size - Discord's own word - against the limit)."""
    head: MediaHead = await fetch_head(attachment.url)
    judge(replace(head, size=attachment.size), allow_video=allow_video)
    return attachment.url


async def _verify_link(link: str, *, allow_video: bool) -> str:
    """Look at the first bytes of the file a link points to."""
    judge(await fetch_head(link), allow_video=allow_video)
    return link


async def verify_media(interaction: Interaction, pick: MediaPick) -> list[str]:
    """Look at the files themselves: are they pictures (videos) of an allowed type and size? Returns their addresses.

    The look takes a moment (it needs requests), so the interaction is deferred first - after that, the screen has to be
    changed with `features.misc.builder.responses.edit_screen`, not by answering the interaction.

    Raises:
        MediaCheckError: For the first picture (in the order they were given) that is none.
    """
    if pick.empty:
        return []

    if not was_deferred(interaction):
        await interaction.response.defer()

    checks = [_verify_upload(item, allow_video=pick.allow_video) for item in pick.uploads]
    checks.extend(_verify_link(link, allow_video=pick.allow_video) for link in pick.links)
    results: Sequence[str | MediaCheckError] = await asyncio.gather(
        *(_verified(check, _where(pick, number)) for number, check in enumerate(checks, start=1))
    )
    addresses: list[str] = []
    for result in results:
        if isinstance(result, MediaCheckError):
            raise result
        addresses.append(result)
    return addresses


def rejected_text(language: SupportedLanguage, error: HTTPException) -> str | None:
    """The message for a change that Discord turned down because of a part of it (a link it does not take) - or `None` if
    the error is another one, which is not for the builder to explain."""
    if error.status != 400 or error.code != INVALID_FORM_BODY:
        return None

    problems: list[str] = rejection_problems(language, error)
    listed: str = (
        "\n".join(f"> {problem}" for problem in problems) or f"> {translate(language, 'builder.errors.rejected_unknown')}"
    )
    return translate(language, "builder.media_check.errors.rejected", where="", problems=listed)


def upload_hint(language: SupportedLanguage) -> str:
    """The note below the upload of a slot that also takes a link."""
    return translate(language, "builder.media_check.hint")


def link_field(language: SupportedLanguage, label: str, *, several: bool = False) -> TextInput:
    """The field for the link of a slot (the alternative to its upload); `several` takes one link per line."""
    key: str = "links_placeholder" if several else "link_placeholder"
    return TextInput(
        label=label,
        placeholder=translate(language, f"builder.media_check.{key}"),
        required=False,
        max_length=MAX_LINKS_LENGTH if several else MAX_EMBED_URL,
        style=TextStyle.paragraph if several else TextStyle.short,
    )
