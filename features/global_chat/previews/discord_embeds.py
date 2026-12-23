import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from discord import Client, Embed, HTTPException, Message

from features.global_chat.common.sanitize import present
from features.global_chat.message_flow.model import LinkLook
from features.global_chat.previews.urls import media_extension


def embed_picture(embed: Embed) -> str | None:
    """The picture Discord found behind a link, as the address of an image: a GIF first (of the image, the thumbnail or the
    video of the embed), else any other picture; an embed of type `gifv` or `image` gives its image or thumbnail even if the
    address does not say what it is. `None` if there is none."""
    candidates: list[str] = present((embed.image.url, embed.thumbnail.url, embed.video.url))
    gif: str | None = next((url for url in candidates if urlsplit(url).path.lower().endswith(".gif")), None)
    if gif is not None:
        return gif

    picture: str | None = next((url for url in candidates if media_extension(url) == "image"), None)
    if picture is not None:
        return picture
    return (embed.image.url or embed.thumbnail.url) if embed.type in ("gifv", "image") else None


@dataclass(frozen=True, slots=True)
class EmbedInfo:
    """What Discord found behind a link of a message: a title, a picture, and whether that picture is a moving one."""

    title: str | None
    picture: str | None
    animated: bool = False
    look: LinkLook | None = None


def embed_look(embed: Embed) -> LinkLook:
    """What the embed Discord made for a link shows. (Below a video Discord shows no description.)"""
    video: bool = embed.type == "video"
    colour = embed.colour
    return LinkLook(
        site=(embed.provider.name or embed.footer.text or "").strip(),
        author=(embed.author.name or "").strip(),
        title=(embed.title or "").strip(),
        description="" if video else (embed.description or "").strip(),
        picture=embed.image.url or embed.thumbnail.url,
        large=video or bool(embed.image.url),
        colour=None if colour is None else colour.value,
    )


def embed_title(embed: Embed) -> str | None:
    """The title Discord gives a link: its title, else the author and the text (what a post of X or TikTok has instead)."""
    title: str = (embed.title or "").strip()
    if title:
        return title
    author: str = (embed.author.name or "").strip()
    text: str = (embed.description or "").strip()
    if author and text:
        return f"{author}: {text}"
    return author or text or None


_MARKDOWN_LINK = re.compile(r"\[([^]]*)]\([^)]*\)")
_HEADING = re.compile(r"^\s*#{1,3}\s")
_MARK = re.compile(r"^\s*(?:#{1,3}|-#)\s*")  # (a heading or a small line: what stands before the text)


def _plain_line(text: str) -> str:
    """One line of a text of Discord's markdown without the marks of the markdown: a heading, bold, a link's address."""
    line: str = _MARK.sub("", _MARKDOWN_LINK.sub(r"\1", text))
    for mark in ("**", "__", "~~", "||", "`"):
        line = line.replace(mark, "")
    return " ".join(line.split()).strip("*_ ")


def _walk_components(node: object, texts: list[str], media: list[str]) -> None:
    """Collect the texts (type 10) and the pictures (a thumbnail, type 11, and the items of a gallery, type 12) of the
    components of a component embed, whatever they are nested in (a container, a section, an action row)."""
    if isinstance(node, list):
        for item in node:
            _walk_components(item, texts, media)
    elif isinstance(node, dict):
        if node.get("type") == 10:
            texts.append(str(node.get("content") or ""))
        pictures: list[object] = [
            node.get("media"),
            *(item.get("media") for item in node.get("items") or [] if isinstance(item, dict)),
        ]
        for picture in pictures:
            if isinstance(picture, dict) and picture.get("url"):
                media.append(str(picture["url"]))
        _walk_components(node.get("components"), texts, media)
        _walk_components(node.get("accessory"), texts, media)


def parse_component_embed(components: object) -> EmbedInfo | None:
    """What a link preview built from components says (a site that has its own layout for Discord, Wikipedia for one): the
    heading - else the first line of text - is the title, the first picture is its picture. `None` if there is neither."""
    texts: list[str] = []
    media: list[str] = []
    _walk_components(components, texts, media)

    lines: list[str] = [line for text in texts for line in text.splitlines() if line.strip()]
    body: list[str] = [line for line in lines if not line.lstrip().startswith("-#")] or lines  # (`-#`: a small label)
    heading: str | None = next((line for line in body if _HEADING.match(line)), None)
    title: str = _plain_line(heading or (body[0] if body else ""))
    picture: str | None = media[0] if media else None
    if not title and picture is None:
        return None
    return EmbedInfo(title or None, picture, picture is not None and urlsplit(picture).path.lower().endswith(".gif"))


def raw_embeds_of(client: Client) -> Callable[[Message], Awaitable[list[dict[str, Any]]]]:
    """How to get the embeds of a message as Discord sent them. The library keeps only what it knows about; the content of a
    link preview built from components is not among it, so the message is asked for once more (and only then)."""

    async def fetch(message: Message) -> list[dict[str, Any]]:
        try:
            data: dict[str, Any] = await client.http.get_message(message.channel.id, message.id)  # type: ignore[assignment]
        except HTTPException, aiohttp.ClientError, TimeoutError, OSError:
            return []
        embeds: list[dict[str, Any]] = data.get("embeds") or []
        return embeds

    return fetch
