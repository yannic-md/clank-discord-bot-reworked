import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from logging import Logger
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from discord import Embed, Message

from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import (
    LINK_CACHE_SECONDS,
    LINK_CACHE_SIZE,
    LINK_EMBED_POLL_SECONDS,
    LINK_EMBED_WAIT_HOSTS,
    LINK_EMBED_WAIT_SECONDS,
    LINK_MAX_CARDS,
    LINK_PREVIEW_TIMEOUT_SECONDS,
    LINK_YOUTUBE_COLOUR,
)
from features.global_chat.message_flow.model import LinkCard, LinkLook
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.previews.discord_embeds import (
    EmbedInfo,
    embed_look,
    embed_picture,
    embed_title,
    parse_component_embed,
)
from features.global_chat.previews.pages import Page, SafeResolver, fetch_page, is_fetchable
from features.global_chat.previews.urls import (
    giphy_gif,
    is_gif_page,
    media_extension,
    preview_links,
    same_link,
    site_kind,
)
from features.global_chat.previews.youtube import YouTubeVideo, fetch_youtube, youtube_id, youtube_thumbnail
from features.global_chat.safety.link_safety import LinkSafety, host_of, registered_domain

logger: Logger = logging.getLogger("discord")


def _merged(own: LinkLook | None, discord: LinkLook | None) -> LinkLook | None:
    """The look of a link from what the fetch found and what Discord's embed says: Discord's preview is the original."""
    if own is None or discord is None:
        return discord or own
    return LinkLook(
        site=discord.site or own.site,
        author=discord.author or own.author,
        # (a preview with an author and no title - a post of X - has none: the title of its page says nothing)
        title=discord.title or ("" if discord.author else own.title),
        description=discord.description or own.description,
        picture=discord.picture or own.picture,
        large=discord.large if discord.picture else own.large,
        colour=own.colour if discord.colour is None else discord.colour,
    )


class LinkPreviewer:
    """Build step that adds a preview for the links of a message: Discord unfurls none that stand in an embed or a layout.

    Direct links to pictures, videos and GIFs are shown as media; Giphy links have their own handling; a YouTube video
    asks the API of YouTube for its title and thumbnail (with the key of the bot, if it has one); every other page gets
    the title it announces itself. A preview never delays the message: whatever is not ready after
    `LINK_PREVIEW_TIMEOUT_SECONDS` is left out, and a link that was looked at lately is not fetched again.

    Many sites keep a bot out or show it a page with nothing on it (a generic title). Discord itself unfurls the links of
    the original message a moment later - these previews are used: for the known sites (and the GIF picker's) they come
    first and are waited for (`LINK_EMBED_WAIT_SECONDS`), for any other link they fill in what the fetch did not find.
    """

    def __init__(
        self,
        safety: LinkSafety,
        *,
        fetch: Callable[[str], Awaitable[Page | None]] | None = None,
        timeout: float = LINK_PREVIEW_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        youtube_key: str = "",
        youtube: Callable[[str], Awaitable[YouTubeVideo | None]] | None = None,
        raw_embeds: Callable[[Message], Awaitable[list[dict[str, Any]]]] | None = None,
    ) -> None:
        """`fetch` finds out what a link points to (it uses the real network by default, safely); `youtube` asks for a
        video by its ID - by default the YouTube API with `youtube_key`, and not at all without a key."""
        self._safety: LinkSafety = safety
        self._fetch: Callable[[str], Awaitable[Page | None]] = fetch or self._network_fetch
        self._timeout: float = timeout
        self._clock: Callable[[], float] = clock
        self._sleep: Callable[[float], Awaitable[None]] = sleep
        self._youtube_key: str = youtube_key
        self._youtube: Callable[[str], Awaitable[YouTubeVideo | None]] | None = youtube or (
            self._network_youtube if youtube_key else None
        )
        self._raw_embeds: Callable[[Message], Awaitable[list[dict[str, Any]]]] | None = raw_embeds
        self._cache: OrderedDict[str, tuple[float, LinkCard | str | None]] = OrderedDict()
        self._session: aiohttp.ClientSession | None = None

    async def close(self) -> None:
        """Close the network session, if one was opened."""
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    def _network_session(self) -> aiohttp.ClientSession:
        """The session of the previews: it only reaches public addresses, never sends cookies and is cheap."""
        open_session: aiohttp.ClientSession | None = self._session
        if open_session is not None:
            return open_session

        connector: aiohttp.TCPConnector = aiohttp.TCPConnector(resolver=SafeResolver(), limit=20, limit_per_host=2)
        timeout: aiohttp.ClientTimeout = aiohttp.ClientTimeout(total=self._timeout)
        session: aiohttp.ClientSession = aiohttp.ClientSession(connector=connector, timeout=timeout, trust_env=False)
        self._session = session
        return session

    async def _network_fetch(self, url: str) -> Page | None:
        """Fetch a page."""
        return await fetch_page(self._network_session(), url)

    async def _network_youtube(self, video_id: str) -> YouTubeVideo | None:
        """Ask the YouTube API for a video."""
        return await fetch_youtube(self._network_session(), video_id, self._youtube_key)

    @staticmethod
    def urls_in(text: str) -> list[str]:
        """The links of a text that get a preview: the first `LINK_MAX_CARDS` of them."""
        return preview_links(text)[:LINK_MAX_CARDS]

    async def step(self, message: Message, _config: GuildConfig, draft: Draft) -> None:
        """Add the previews of the links of the message to the draft."""
        results: list[tuple[str, LinkCard | str | None]] = await self._results(message.content)
        wanted: list[str] = [url for url, result in results if self._wants_embed(url, result)]
        found: dict[str, EmbedInfo] = await self._from_discord(message, wanted) if wanted else {}

        combined: list[tuple[str, LinkCard | str | None]] = []
        for url, result in results:
            better: LinkCard | str | None = self._combine(url, result, found.get(url))
            if better != result:
                self._remember(url, better)  # (an edit of the text finds it again)
            combined.append((url, better))

        media, cards = self._split(combined)
        draft.media_urls.extend(media)
        draft.attachments.extend({"kind": "url", "source": "link", "url": url} for url in media)
        draft.cards.extend(cards)

    async def previews(self, text: str) -> tuple[list[str], list[LinkCard]]:
        """The media and the cards for the links of a text (only those that were ready in time)."""
        return self._split(await self._results(text))

    async def _results(self, text: str) -> list[tuple[str, LinkCard | str | None]]:
        """Every link of a text that may be looked at, with what it became (`None`: nothing, or not ready in time)."""
        urls: list[str] = [url for url in self.urls_in(text) if self._allowed(url)]
        if not urls:
            return []

        tasks: list[asyncio.Task[LinkCard | str | None]] = [asyncio.create_task(self._preview(url)) for url in urls]
        _, pending = await asyncio.wait(tasks, timeout=self._timeout)
        for task in pending:
            task.cancel()

        return [
            (url, None if task in pending or task.cancelled() or task.exception() is not None else task.result())
            for url, task in zip(urls, tasks, strict=True)
        ]

    @staticmethod
    def _split(results: list[tuple[str, LinkCard | str | None]]) -> tuple[list[str], list[LinkCard]]:
        """The media addresses and the cards among the results of the links."""
        media: list[str] = [result for _, result in results if isinstance(result, str)]
        cards: list[LinkCard] = [result for _, result in results if isinstance(result, LinkCard)]
        return media, cards

    @staticmethod
    def _wants_embed(url: str, result: LinkCard | str | None) -> bool:
        """Whether Discord's own preview of a link is looked at: for anything the fetch found nothing for, and for a known
        site (its title is often a generic one) unless the API of the site gave the title itself."""
        if isinstance(result, LinkCard):
            return not result.exact and site_kind(url) != "link"
        return result is None

    @staticmethod
    def _combine(url: str, result: LinkCard | str | None, info: EmbedInfo | None) -> LinkCard | str | None:
        """What a link becomes with what Discord found: the title of Discord for a known site, a card for a link the fetch
        found nothing for, and the GIF of a link to a GIF (it is a picture, not a page)."""
        if info is None or isinstance(result, str):
            return result

        kind: str = result.kind if result is not None else site_kind(url)
        picture: str | None = info.picture if kind == "youtube" else None
        if result is not None:
            look: LinkLook | None = _merged(result.look, info.look)
            return replace(result, title=info.title or result.title, image_url=picture or result.image_url, look=look)
        if info.animated and info.picture:
            return info.picture
        return LinkCard(url, info.title, kind, picture, look=info.look) if info.title else None

    async def _from_discord(self, message: Message, urls: list[str]) -> dict[str, EmbedInfo]:
        """What Discord found behind links of the original message, by link. The embeds of a message come a moment after
        it (the message is updated in place): for the links of a known site and of `LINK_EMBED_WAIT_HOSTS` they are
        waited for, for any other link only what is there already is used."""
        found: dict[str, EmbedInfo] = {}
        raw: dict[str, list[dict[str, Any]]] = {}  # (the embeds as Discord sent them, asked for once at most)
        waited: float = 0.0
        while True:
            for url in urls:
                if url not in found and (info := await self._info_of(message, url, raw)) is not None:
                    found[url] = info

            waiting: list[str] = [url for url in urls if url not in found and self._is_waited_for(url)]
            if not waiting or waited >= LINK_EMBED_WAIT_SECONDS:
                empty: list[str] = [url for url in urls if url in found and not (found[url].title or found[url].picture)]
                for url in [*waiting, *empty]:  # (what Discord did send, so that a link that stays empty can be understood)
                    seen = [
                        (embed.type, embed.url, bool(embed.title), bool(embed.image.url), bool(embed.thumbnail.url))
                        for embed in message.embeds
                    ]
                    logger.info(
                        "Discord found no preview behind %s (embeds: type, url, title, image, thumbnail): %s", url, seen
                    )
                return found
            await self._sleep(LINK_EMBED_POLL_SECONDS)
            waited += LINK_EMBED_POLL_SECONDS

    @staticmethod
    def _is_waited_for(url: str) -> bool:
        """Whether the embed of a link is worth waiting for: the link is one to a known site or to the GIF picker's."""
        host: str | None = host_of(url)
        return host is not None and (site_kind(url) != "link" or registered_domain(host) in LINK_EMBED_WAIT_HOSTS)

    async def _info_of(self, message: Message, url: str, raw: dict[str, list[dict[str, Any]]]) -> EmbedInfo | None:
        """What the embed of the message that belongs to this link says - the picture only if its site may be looked at.
        A message with one link and one embed has them belong together, whatever the address in the embed says."""
        embed: Embed | None = next((found for found in message.embeds if same_link(found.url or "", url)), None)
        if embed is None and len(self.urls_in(message.content)) == 1 and len(message.embeds) == 1:
            embed = message.embeds[0]
        if embed is None:
            return None

        if str(embed.type) == "components":  # (a type the library does not know yet)
            info: EmbedInfo | None = await self._component_info(message, embed, raw)
            return self._checked(info) if info is not None else EmbedInfo(None, None)

        picture: str | None = embed_picture(embed)
        animated: bool = picture is not None and (embed.type == "gifv" or urlsplit(picture).path.lower().endswith(".gif"))
        return self._checked(EmbedInfo(embed_title(embed), picture, animated, embed_look(embed)))

    async def _component_info(
        self, message: Message, embed: Embed, raw: dict[str, list[dict[str, Any]]]
    ) -> EmbedInfo | None:
        """What a link preview built from components says: Discord's library does not keep them, so the embeds of the message
        are fetched as Discord sent them (once for all the links of the message)."""
        raw_embeds = self._raw_embeds
        if raw_embeds is None:
            return None
        if "embeds" not in raw:
            raw["embeds"] = await raw_embeds(message)
        for data in raw["embeds"]:
            if data.get("type") == "components" and same_link(str(data.get("url") or ""), embed.url or ""):
                return parse_component_embed(data.get("components"))
        return None

    def _is_gif(self, picture: str) -> bool:
        """Whether a picture a page names is a GIF that may be shown."""
        return urlsplit(picture).path.lower().endswith(".gif") and self._may_show(picture)

    def _checked(self, info: EmbedInfo) -> EmbedInfo:
        """The same without any picture whose site may not be looked at."""
        if info.picture is not None and not self._may_show(info.picture):
            info = replace(info, picture=None, animated=False)
        look: LinkLook | None = info.look
        if look is not None and look.picture is not None and not self._may_show(look.picture):
            info = replace(info, look=replace(look, picture=None))
        return info

    def _may_show(self, picture: str) -> bool:
        """Whether a picture a preview names may be shown."""
        return is_fetchable(picture) and self._allowed(picture)

    def _remember(self, url: str, result: LinkCard | str | None) -> None:
        """Keep what a link became for `LINK_CACHE_SECONDS` (the oldest are forgotten past `LINK_CACHE_SIZE`)."""
        self._cache[url] = (self._clock() + LINK_CACHE_SECONDS, result)
        self._cache.move_to_end(url)
        while len(self._cache) > LINK_CACHE_SIZE:
            self._cache.popitem(last=False)

    def _allowed(self, url: str) -> bool:
        """Whether a link may be looked at - a link that is not allowed to be sent is not fetched either."""
        return self._safety.first_problem(url) is None

    async def _preview(self, url: str) -> LinkCard | str | None:
        """What a link becomes: a media address, a card, or nothing - from the cache if it was looked at lately."""
        cached: tuple[float, LinkCard | str | None] | None = self._cache.get(url)
        if cached is not None and cached[0] > self._clock():
            self._cache.move_to_end(url)
            return cached[1]

        try:
            result: LinkCard | str | None = await self._resolve(url)
        except aiohttp.ClientError, OSError, TimeoutError, ValueError:
            logger.debug("No preview for %s", url)
            result = None

        self._remember(url, result)
        return result

    async def _resolve(self, url: str) -> LinkCard | str | None:
        """Work out what a link points to."""
        if (kind := media_extension(url)) is not None:
            return url if kind in ("image", "video") else None
        if (gif := giphy_gif(url)) is not None:
            return gif
        if (video := youtube_id(url)) is not None:
            youtube = self._youtube
            if youtube is not None and (known := await youtube(video)) is not None:
                thumbnail: str = known.thumbnail or youtube_thumbnail(video)
                look: LinkLook = self._video_look(known.title, thumbnail, known.channel)
                return LinkCard(url, known.title, "youtube", thumbnail, exact=True, look=look)
            page: Page | None = await self._fetch(url)
            title: str = page.title if page and page.title else "YouTube"
            thumbnail = youtube_thumbnail(video)
            return LinkCard(url, title, "youtube", thumbnail, look=self._video_look(title, thumbnail))

        found: Page | None = await self._fetch(url)
        if found is None:
            return None
        if found.media_kind is not None:
            return url
        if found.image is not None and is_gif_page(url) and self._is_gif(found.image):
            return found.image  # (the page of a GIF names the GIF itself: it is a picture, not a page)
        if not found.title:
            return None
        return LinkCard(url, found.title, site_kind(url), look=self._page_look(found))

    @staticmethod
    def _video_look(title: str, thumbnail: str, channel: str = "") -> LinkLook:
        """How Discord previews a video of YouTube."""
        return LinkLook("YouTube", channel, title, picture=thumbnail, large=True, colour=LINK_YOUTUBE_COLOUR)

    def _page_look(self, page: Page) -> LinkLook:
        """What the preview of a page shows."""
        picture: str | None = page.image if page.image is not None and self._may_show(page.image) else None
        return LinkLook(
            site=page.site,
            title=page.title,
            description=page.description,
            picture=picture,
            large=page.large_image,
            colour=page.colour,
        )
