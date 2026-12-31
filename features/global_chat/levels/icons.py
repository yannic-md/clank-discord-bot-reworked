import asyncio
import io
import logging
from collections.abc import Awaitable, Callable
from logging import Logger

import aiohttp
from PIL import Image

from features.global_chat.config import RANK_ICON_TIMEOUT_SECONDS
from features.global_chat.levels.ranks import Rank

logger: Logger = logging.getLogger("discord")

# (the host of the pictures, Imgur, turns the usual names of libraries down with "429 Too Many Requests" - discord.py's too)
USER_AGENT: str = "ClankBot/1.0"


async def download(url: str) -> bytes:
    """What is behind a link (raises if the host does not answer with it)."""
    async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as session, session.get(url) as response:
        response.raise_for_status()
        return await response.read()


def _check_picture(data: bytes) -> None:
    """Raise if `data` is no picture Pillow reads (a link can answer with anything)."""
    with Image.open(io.BytesIO(data)) as picture:
        picture.verify()


class RankIcons:
    """The pictures of the ranks."""

    def __init__(self, fetch: Callable[[str], Awaitable[bytes]] = download) -> None:
        """Create it; nothing is fetched before a card needs it. `fetch` gets what is behind a link."""
        self._fetch: Callable[[str], Awaitable[bytes]] = fetch
        self._cache: dict[str, bytes] = {}

    async def of(self, rank: Rank) -> bytes | None:
        """The picture of `rank`, `None` if it cannot be had right now (it is asked for again then)."""
        cached: bytes | None = self._cache.get(rank.icon_url)
        if cached is not None:
            return cached

        # noinspection PyBroadException
        try:
            data: bytes = await asyncio.wait_for(self._fetch(rank.icon_url), RANK_ICON_TIMEOUT_SECONDS)
            _check_picture(data)
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            logger.info("Could not get the picture of the rank %s: %s", rank.key, type(error).__name__)
            return None
        except Exception:
            logger.exception("Could not get the picture of the rank %s", rank.key)
            return None
        self._cache[rank.icon_url] = data
        return data
