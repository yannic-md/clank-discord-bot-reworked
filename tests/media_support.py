from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Attachment, HTTPException

from features.misc.builder import media_check
from features.misc.builder.media_check import MediaHead

PNG: bytes = b"\x89PNG\r\n\x1a\n" + bytes(56)
JPEG: bytes = b"\xff\xd8\xff\xe0" + bytes(60)
GIF: bytes = b"GIF89a" + bytes(58)
WEBP: bytes = b"RIFF\x00\x00\x00\x00WEBP" + bytes(52)
BMP: bytes = b"BM" + bytes(4) + bytes(4) + bytes(4) + (40).to_bytes(4, "little") + bytes(46)
MP4: bytes = b"\x00\x00\x00\x18ftypmp42" + bytes(52)
WEBM: bytes = b"\x1a\x45\xdf\xa3" + bytes(60)
DOCUMENT: bytes = b"just some text, no picture" + bytes(38)


def head_of(url: str) -> MediaHead:
    """What a request for the start of `url` brings in the tests: a video if it ends like one, else a picture."""
    if url.endswith((".mp4", ".mov")):
        return MediaHead(MP4, 1_000, "video/mp4")
    if url.endswith(".webm"):
        return MediaHead(WEBM, 1_000, "video/webm")
    return MediaHead(PNG, 1_000, "image/png")


@pytest.fixture(autouse=True)
def media_network(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The network of the picture check: every address holds a small picture (a video if it ends like one). It is on for
    every test (no test makes a request), a test asks for it to say something else with `media_network.side_effect = ...`
    (or `.return_value`)."""
    fetched = AsyncMock(side_effect=head_of)
    monkeypatch.setattr(media_check, "fetch_head", fetched)
    return fetched


def an_upload(
    *,
    filename: str = "image.png",
    content_type: str | None = "image/png",
    url: str = "https://cdn.example/a.png",
    size: int = 1_000,
) -> MagicMock:
    """An uploaded file (an `Attachment`) of the size `size`."""
    attachment = MagicMock(spec=Attachment)
    attachment.filename, attachment.content_type, attachment.url, attachment.size = filename, content_type, url, size
    return attachment


def discord_refusal(
    status: int = 400,
    code: int = 50035,
    text: str = "Invalid Form Body\nIn embeds.0.image.url: Not a well formed URL.",
) -> HTTPException:
    """The error Discord answers with when it turns a message down (by default: because of a link it does not take)."""
    return HTTPException(SimpleNamespace(status=status, reason="x"), {"code": code, "message": text})
