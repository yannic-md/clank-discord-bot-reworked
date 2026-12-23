import json
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import aiohttp

from features.global_chat.config import (
    YOUTUBE_API_URL,
    YOUTUBE_MAX_BYTES,
)


def youtube_id(url: str) -> str | None:
    """The ID of a YouTube video link, or `None` if the link is not one."""
    parts = urlsplit(url)
    host: str = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        return parts.path.strip("/").split("/")[0] or None
    if host in ("youtube.com", "music.youtube.com") and parts.path == "/watch":
        return parse_qs(parts.query).get("v", [None])[0]
    if host == "youtube.com" and parts.path.startswith(("/shorts/", "/embed/")):
        return parts.path.split("/")[2] if len(parts.path.split("/")) > 2 else None
    return None


@dataclass(frozen=True, slots=True)
class YouTubeVideo:
    """What the YouTube API knows about a video: its title, the biggest thumbnail it has and whose channel it is on."""

    title: str
    thumbnail: str | None
    channel: str = ""


THUMBNAIL_SIZES: tuple[str, ...] = ("maxres", "standard", "high", "medium", "default")


def youtube_thumbnail(video_id: str) -> str:
    """The thumbnail every video has (a smaller one than the best, but there is always one - no API needed)."""
    return f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"


def parse_youtube(data: object) -> YouTubeVideo | None:
    """The video in an answer of the API (`videos?part=snippet`), or `None` if there is none (private, deleted, unknown)."""
    try:
        snippet = data["items"][0]["snippet"]  # type: ignore[index]
        title: str = " ".join(str(snippet["title"]).split())
        channel: str = " ".join(str(snippet.get("channelTitle", "")).split())
        thumbnails: dict[str, dict[str, str]] = snippet.get("thumbnails", {})
        thumbnail: str | None = next((thumbnails[size]["url"] for size in THUMBNAIL_SIZES if size in thumbnails), None)
    except KeyError, IndexError, TypeError, AttributeError:
        return None
    return YouTubeVideo(title, thumbnail, channel) if title else None


async def fetch_youtube(session: aiohttp.ClientSession, video_id: str, key: str) -> YouTubeVideo | None:
    """Ask the YouTube Data API for a video. The key is only sent to Google and is never written to a log: nothing that
    contains the address of the request (an error of the connection does) is ever logged."""
    parameters: dict[str, str] = {
        "part": "snippet",
        "id": video_id,
        "key": key,
        "fields": "items(snippet(title,thumbnails,channelTitle))",
    }
    async with session.get(YOUTUBE_API_URL, params=parameters) as response:
        if response.status != 200:
            return None
        raw: bytes = await response.content.read(YOUTUBE_MAX_BYTES)
    return parse_youtube(json.loads(raw))
