import re
from urllib.parse import urlsplit

from features.global_chat.config import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
)
from features.global_chat.previews.youtube import youtube_id
from features.global_chat.safety.link_safety import host_of, registered_domain

_URL = re.compile(r"https?://[^\s<>\[\]|]+", re.IGNORECASE)  # (a bracket of a link has to be balanced, see `trim_url`)
_INVITE_HOSTS: frozenset[str] = frozenset({"discord.gg", "discord.com", "discordapp.com"})
GIF_SITES: frozenset[str] = frozenset({"giphy.com", "klipy.com", "tenor.com"})
"""The sites whose pages stand for a GIF, by registered domain."""


def preview_links(text: str) -> list[str]:
    """The links of a text, in order, without Discord invites and without duplicates."""
    found: list[str] = []
    for match in _URL.finditer(text):
        url: str = trim_url(match.group(0))
        host: str = (urlsplit(url).hostname or "").removeprefix("www.")
        if host in _INVITE_HOSTS and ("/invite/" in url or host == "discord.gg"):
            continue
        if url not in found:
            found.append(url)
    return found


def is_gif_page(url: str) -> bool:
    """Whether a link leads to the page of a GIF."""
    return registered_domain(host_of(url) or "") in GIF_SITES


def trim_url(url: str) -> str:
    """A link as it was meant, cut out of the text around it: without a full stop, comma or quote behind it and without a
    closing parenthesis that belongs to the text (`(see https://example.com/a)`) - one that closes an opening one in the
    link itself stays (`https://en.wikipedia.org/wiki/Python_(programming_language)`)."""
    while True:
        trimmed: str = url.rstrip(".,;:!?'\"")
        if trimmed.endswith(")") and trimmed.count(")") > trimmed.count("("):
            trimmed = trimmed[:-1]
        if trimmed == url:
            return url
        url = trimmed


def giphy_gif(url: str) -> str | None:
    """The address of the GIF behind a Giphy page (`giphy.com/gifs/some-name-AbC123`)."""
    parts = urlsplit(url)
    if (parts.hostname or "").removeprefix("www.") != "giphy.com" or not parts.path.startswith("/gifs/"):
        return None

    slug: str = parts.path.removeprefix("/gifs/").strip("/").split("/")[-1]
    identifier: str = slug.split("-")[-1]
    return f"https://media.giphy.com/media/{identifier}/giphy.gif" if identifier else None


def media_extension(url: str) -> str | None:
    """`image` or `video` if the path of the link ends like a media file."""
    path: str = urlsplit(url).path.lower()
    if any(path.endswith(extension) for extension in IMAGE_EXTENSIONS):
        return "image"
    if any(path.endswith(extension) for extension in VIDEO_EXTENSIONS):
        return "video"
    return None


KNOWN_SITES: dict[str, str] = {
    "twitch.tv": "twitch",
    "twitter.com": "x",
    "x.com": "x",
    "reddit.com": "reddit",
    "redd.it": "reddit",
    "github.com": "github",
    "spotify.com": "spotify",
    "wikipedia.org": "wikipedia",
    "steampowered.com": "steam",
    "steamcommunity.com": "steam",
    "tiktok.com": "tiktok",
}
"""The sites that get a title of their own above their link (`global_chat.message.share.<kind>`), by registered domain."""
KNOWN_HOSTS: dict[str, str] = {"music.apple.com": "apple_music"}
"""... and the ones that are only a part of a bigger site (Apple Music is no other page of apple.com), by exact host."""


def site_kind(url: str) -> str:
    """What a link is, to say it above the title: a YouTube video, a post, a repository ... - else just `link`."""
    if youtube_id(url) is not None:
        return "youtube"
    host: str | None = host_of(url)
    if host is None:
        return "link"
    return KNOWN_HOSTS.get(host) or KNOWN_SITES.get(registered_domain(host), "link")


_LINK_ALIASES: dict[str, str] = {"twitter.com": "x.com", "mobile.twitter.com": "x.com", "m.youtube.com": "youtube.com"}


def same_link(first: str, second: str) -> bool:
    """Whether two addresses are the same link as far as a preview is concerned: the same page, whatever the `www.`, a
    trailing slash, the mobile site or the old name of X; two links to one YouTube video are one link too."""
    video: str | None = youtube_id(first)
    if video is not None:
        return video == youtube_id(second)

    def key(link: str) -> tuple[str, str, str]:
        parts = urlsplit(link)
        host: str = host_of(link) or ""
        return _LINK_ALIASES.get(host, host.removeprefix("m.")), parts.path.rstrip("/"), parts.query

    return key(first) == key(second)
