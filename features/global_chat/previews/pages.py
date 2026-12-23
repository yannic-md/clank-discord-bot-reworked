import ipaddress
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.resolver import DefaultResolver

from features.global_chat.config import (
    LINK_MAX_HTML_BYTES,
    LINK_MAX_REDIRECTS,
)

ALLOWED_PORTS: frozenset[int | None] = frozenset({None, 80, 443})
_HEX_COLOUR = re.compile(r"#(?:[0-9a-fA-F]{3}){1,2}")


class SafeResolver(AbstractResolver):
    """Looks addresses up for the link previews - and only hands out public ones.

    A link in a chat that hundreds of servers read must not make the bot ask for something inside of its own network
    (`http://localhost`, `http://192.168.0.1`, a cloud's metadata address, or a name that points there). The check is made
    at the moment the connection is made, so a name that answers differently a second later is no way around it.
    """

    def __init__(self, inner: AbstractResolver | None = None) -> None:
        """Wrap the resolver that does the actual lookup."""
        self._inner: AbstractResolver = inner or DefaultResolver()

    async def resolve(self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET) -> list[ResolveResult]:
        """The public addresses of a host; raises `OSError` if it has none."""
        public: list[ResolveResult] = [
            found for found in await self._inner.resolve(host, port, family) if ipaddress.ip_address(found["host"]).is_global
        ]
        if not public:
            raise OSError(f"{host} has no public address")
        return public

    async def close(self) -> None:
        """Close the resolver behind this one."""
        await self._inner.close()


@dataclass(frozen=True, slots=True)
class Page:
    """What a fetched page says about itself."""

    url: str
    title: str = ""
    description: str = ""
    site: str = ""
    image: str | None = None
    media_kind: str | None = None
    """`image` or `video` if the address is the media itself, not a page."""
    colour: int | None = None
    """The colour the page names for itself (`theme-color`)."""
    large_image: bool = False
    """The page wants its picture shown large."""


class _HeadParser(HTMLParser):
    """Collects the title and the meta tags (OpenGraph, Twitter, description) of a page, up to the end of its head."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title: str = ""
        self._in_title: bool = False
        self.done: bool = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            values: dict[str, str] = {name: value for name, value in attrs if value is not None}
            key: str | None = values.get("property") or values.get("name")
            if key and "content" in values:
                self.meta.setdefault(key.lower(), values["content"])
        elif tag == "body":
            self.done = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "head":
            self.done = True

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def _colour(text: str) -> int | None:
    """A colour written as `#rgb` or `#rrggbb`, `None` for anything else."""
    if _HEX_COLOUR.fullmatch(text) is None:
        return None
    digits: str = text[1:]
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    return int(digits, 16)


def parse_page(url: str, html: str) -> Page:
    """What the head of a page (OpenGraph first, then Twitter, then the plain tags) says about it."""
    parser: _HeadParser = _HeadParser()
    parser.feed(html)
    parser.close()

    def first(*keys: str) -> str:
        return next((parser.meta[key].strip() for key in keys if parser.meta.get(key, "").strip()), "")

    image: str = first("og:image", "og:image:url", "twitter:image")
    absolute: str | None = urljoin(url, image) if image else None
    return Page(
        url=url,
        title=first("og:title", "twitter:title") or " ".join(parser.title.split()),
        description=first("og:description", "twitter:description", "description"),
        site=first("og:site_name"),
        image=absolute if absolute and absolute.startswith(("http://", "https://")) else None,
        colour=_colour(first("theme-color")),
        large_image=first("twitter:card") == "summary_large_image" or first("og:type").startswith("video"),
    )


def is_fetchable(url: str) -> bool:
    """Whether a link may be fetched at all: http(s), a normal port, and a name (an IP number is never fetched)."""
    try:
        parts = urlsplit(url)
        host: str | None = parts.hostname
        port: int | None = parts.port
    except ValueError:
        return False

    if parts.scheme not in ("http", "https") or host is None or port not in ALLOWED_PORTS:
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return "." in host and host != "localhost"
    return False


PAGE_HEADERS: dict[str, str] = {
    "Accept": "text/html,*/*;q=0.5",
    "User-Agent": "Mozilla/5.0 (compatible; GlobalChatLinkPreview/1.0)",  # (some sites do not answer a client with no name)
}


async def fetch_page(session: aiohttp.ClientSession, url: str) -> Page | None:
    """Fetch what a link points to: the head of a page, or - if it is an image or a video - nothing but the fact.

    Follows at most `LINK_MAX_REDIRECTS` redirects (each one is checked again), reads at most `LINK_MAX_HTML_BYTES` and
    gives up on anything that is not HTML or media. Returns `None` if there is nothing to show.
    """
    current: str = url
    for _ in range(LINK_MAX_REDIRECTS + 1):
        if not is_fetchable(current):
            return None

        async with session.get(current, allow_redirects=False, headers=PAGE_HEADERS) as response:
            if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                current = urljoin(current, response.headers["Location"])
                continue
            if response.status != 200:
                return None

            kind: str = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if kind.startswith(("image/", "video/")):
                return Page(url, media_kind=kind.split("/")[0])
            if kind not in ("text/html", "application/xhtml+xml"):
                return None

            raw: bytes = await response.content.read(LINK_MAX_HTML_BYTES)
            return parse_page(current, raw.decode(response.get_encoding() or "utf-8", errors="replace"))
    return None
