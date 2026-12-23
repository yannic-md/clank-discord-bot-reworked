import asyncio
import json
import logging
import socket
from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp.resolver import DefaultResolver
from discord import Embed, HTTPException, NotFound

from core.enums.language import SupportedLanguage
from features.global_chat.config import (
    LINK_CACHE_SECONDS,
    LINK_EMBED_WAIT_SECONDS,
    LINK_MAX_HTML_BYTES,
    LINK_YOUTUBE_COLOUR,
)
from features.global_chat.message_flow.model import InviteCard, LinkCard, LinkLook
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.previews import links as links_module
from features.global_chat.previews.discord_embeds import (
    EmbedInfo,
    embed_look,
    embed_picture,
    embed_title,
    parse_component_embed,
    raw_embeds_of,
)
from features.global_chat.previews.invite_cards import InviteCards
from features.global_chat.previews.links import LinkPreviewer
from features.global_chat.previews.pages import Page, SafeResolver, fetch_page, is_fetchable, parse_page
from features.global_chat.previews.urls import giphy_gif, media_extension, same_link, site_kind
from features.global_chat.previews.youtube import YouTubeVideo, fetch_youtube, parse_youtube, youtube_id
from features.global_chat.safety.link_safety import LinkSafety
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock, last_await
from tests.global_chat.runtime_support import connect, make_runtime
from tests.shared_support import reread

ENGLISH = SupportedLanguage.ENGLISH
CONFIG = connect(make_runtime())


def _bare(cards: Iterable[Any]) -> list[Any]:
    """The link cards without their looks."""
    return [replace(card, look=None) for card in cards]


#
#                                       SAFE LOOKUP
#


class FakeResolver:
    def __init__(self, *addresses: str) -> None:
        self.addresses = addresses
        self.closed = False

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET) -> list[dict[str, Any]]:
        return [
            {"hostname": host, "host": address, "port": port, "family": family, "proto": 0, "flags": 0}
            for address in self.addresses
        ]

    async def close(self) -> None:
        self.closed = True


async def test_only_public_addresses_are_handed_out() -> None:
    resolver = SafeResolver(FakeResolver("127.0.0.1", "93.184.216.34", "10.0.0.5", "169.254.169.254"))  # type: ignore[arg-type]

    found = await resolver.resolve("example.com", 443)

    assert [item["host"] for item in found] == ["93.184.216.34"]


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.1.10", "::1", "169.254.169.254", "0.0.0.0"])
async def test_a_name_that_points_into_the_own_network_is_refused(address: str) -> None:
    with pytest.raises(OSError, match="no public address"):
        await SafeResolver(FakeResolver(address)).resolve("evil.example")  # type: ignore[arg-type]


async def test_the_resolver_behind_the_safe_one_is_closed_with_it() -> None:
    inner = FakeResolver()

    await SafeResolver(inner).close()  # type: ignore[arg-type]

    assert inner.closed is True


async def test_the_safe_resolver_uses_aiohttps_own_by_default() -> None:
    assert isinstance(SafeResolver()._inner, DefaultResolver)


@pytest.mark.parametrize(
    ("url", "fetchable"),
    [
        ("https://example.com/page", True),
        ("http://example.com:80/", True),
        ("https://example.com:443/", True),
        ("https://example.com:8080/", False),
        ("ftp://example.com/", False),
        ("https://127.0.0.1/", False),
        ("https://[::1]/", False),
        ("http://localhost/", False),
        ("http://intranet/", False),
        ("https:///nothing", False),
        ("http://example.com:notaport/", False),
    ],
)
def test_which_links_may_be_fetched_at_all(url: str, fetchable: bool) -> None:
    assert is_fetchable(url) is fetchable


#
#                                       PARSING PAGES
#

PAGE = """<html><head>
<title> Plain   title </title>
<meta property="og:title" content="The Title">
<meta property="og:description" content="About it">
<meta property="og:site_name" content="Example Site">
<meta property="og:image" content="/img/cover.png">
<meta name="description" content="plain description">
</head><body><meta property="og:title" content="Not this one"></body></html>"""


def test_a_page_says_what_it_is_in_its_head() -> None:
    page = parse_page("https://example.com/post/1", PAGE)

    assert page == Page(
        "https://example.com/post/1", "The Title", "About it", "Example Site", "https://example.com/img/cover.png"
    )


def test_the_plain_tags_are_used_when_the_page_has_no_opengraph() -> None:
    page = parse_page("https://example.com/", "<head><title> Hello  World </title><meta name='description' content='d'>")

    assert (page.title, page.description, page.site, page.image) == ("Hello World", "d", "", None)


def test_twitter_tags_come_second_and_an_image_without_an_address_is_ignored() -> None:
    page = parse_page(
        "https://example.com/",
        "<head><meta name='twitter:title' content='T'><meta name='twitter:image' content='data:image/png;base64,x'></head>",
    )

    assert (page.title, page.image) == ("T", None)


class FakeResponse:
    def __init__(
        self, status: int = 200, headers: dict[str, str] | None = None, body: bytes = b"", encoding: str | None = "utf-8"
    ) -> None:
        self.status = status
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.content = SimpleNamespace(read=AsyncMock(return_value=body))
        self._encoding = encoding

    def get_encoding(self) -> str | None:
        return self._encoding

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


class FakeSession:
    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = list(responses)
        self.requested: list[str] = []
        self.headers: list[dict[str, str]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        assert kwargs["allow_redirects"] is False
        self.requested.append(url)
        self.headers.append(kwargs["headers"])
        return self.responses.pop(0)


async def test_a_page_is_fetched_and_read() -> None:
    session = FakeSession(FakeResponse(body=PAGE.encode()))

    page = await fetch_page(session, "https://example.com/post")  # type: ignore[arg-type]

    assert page is not None
    assert page.title == "The Title"
    (headers,) = session.headers  # (the request has a name: some sites do not answer one without)
    assert headers["User-Agent"].startswith("Mozilla/5.0 (compatible; ") and "text/html" in headers["Accept"]


async def test_redirects_are_followed_a_few_times_and_checked_every_time() -> None:
    session = FakeSession(
        FakeResponse(301, {"Location": "/moved"}),
        FakeResponse(302, {"Location": "https://other.example/final"}),
        FakeResponse(body=PAGE.encode(), encoding=None),
    )

    page = await fetch_page(session, "https://example.com/start")  # type: ignore[arg-type]

    assert session.requested == ["https://example.com/start", "https://example.com/moved", "https://other.example/final"]
    assert page is not None
    assert page.url == "https://other.example/final"


@pytest.mark.parametrize(
    "responses",
    [
        [FakeResponse(301, {"Location": "http://127.0.0.1/admin"})],  # a redirect into the own network
        [FakeResponse(301, {"Location": "https://example.com/again"})] * 4,  # too many redirects
        [FakeResponse(404)],
        [FakeResponse(200, {"Content-Type": "application/pdf"}, b"%PDF")],
        [FakeResponse(301, {})],  # a redirect without a target is no page either
    ],
)
async def test_what_is_not_a_page_or_not_to_be_followed_gives_nothing(responses: list[FakeResponse]) -> None:
    assert await fetch_page(FakeSession(*responses), "https://example.com/start") is None  # type: ignore[arg-type]


@pytest.mark.parametrize(("kind", "family"), [("image/png", "image"), ("video/mp4", "video")])
async def test_a_link_that_is_media_says_so_without_reading_it(kind: str, family: str) -> None:
    response = FakeResponse(200, {"Content-Type": kind})

    page = await fetch_page(FakeSession(response), "https://example.com/blob")  # type: ignore[arg-type]

    assert page == Page("https://example.com/blob", media_kind=family)
    response.content.read.assert_not_awaited()


async def test_a_page_is_read_only_up_to_the_limit() -> None:
    response = FakeResponse(body=b"<head></head>")

    await fetch_page(FakeSession(response), "https://example.com/")  # type: ignore[arg-type]

    assert last_await(response.content.read).args == (LINK_MAX_HTML_BYTES,)


#
#                                       KNOWN SITES
#


@pytest.mark.parametrize(
    ("url", "video"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?t=5", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/watch?v=abc", "abc"),
        ("https://youtube.com/shorts/xyz123", "xyz123"),
        ("https://music.youtube.com/watch?v=song", "song"),
        ("https://www.youtube.com/channel/UC123", None),
        ("https://youtube.com/shorts", None),
        ("https://youtu.be/", None),
        ("https://example.com/watch?v=abc", None),
    ],
)
def test_the_video_of_a_youtube_link(url: str, video: str | None) -> None:
    assert youtube_id(url) == video


@pytest.mark.parametrize(
    ("url", "gif"),
    [
        ("https://giphy.com/gifs/funny-cat-AbC123", "https://media.giphy.com/media/AbC123/giphy.gif"),
        ("https://www.giphy.com/gifs/AbC123", "https://media.giphy.com/media/AbC123/giphy.gif"),
        ("https://giphy.com/search/cats", None),
        ("https://example.com/gifs/x-1", None),
        ("https://giphy.com/gifs/", None),
    ],
)
def test_the_gif_of_a_giphy_page(url: str, gif: str | None) -> None:
    assert giphy_gif(url) == gif


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://cdn.example/a.PNG", "image"),
        ("https://cdn.example/a.avif", "image"),
        ("https://cdn.example/a.gif?x=1", "image"),
        ("https://cdn.example/clip.mp4", "video"),
        ("https://cdn.example/a.txt", None),
    ],
)
def test_a_link_that_ends_like_a_media_file(url: str, kind: str | None) -> None:
    assert media_extension(url) == kind


#
#                                       PREVIEWS
#


class Previews:
    def __init__(self, pages: Mapping[Any, Page | BaseException | None] | None = None, **options: Any) -> None:
        self.pages = pages or {}
        self.fetched: list[str] = []
        self.clock = ManualClock()
        self.slept: list[float] = []  # (the waits for the embeds of Discord, see `_step`)
        self.late: Embed | None = None  # (an embed that Discord adds to the message during the second wait)

        async def fetch(url: str) -> Page | None:
            self.fetched.append(url)
            result = self.pages.get(url)
            if isinstance(result, BaseException):
                raise result
            return result

        self.previewer = LinkPreviewer(LinkSafety(), fetch=fetch, clock=self.clock, **options)


def test_the_links_of_a_text_that_can_get_a_preview() -> None:
    text = (
        "a https://example.com/1, b https://example.com/1 c https://discord.gg/abc d https://discord.com/invite/xyz "
        "e https://discord.com/channels/1/2/3 f (https://one.example) g https://two.example h https://three.example"
    )

    assert LinkPreviewer.urls_in(text) == [
        "https://example.com/1",
        "https://discord.com/channels/1/2/3",
        "https://one.example",
    ]


@pytest.mark.parametrize(
    ("text", "urls"),
    [
        (
            "https://en.wikipedia.org/wiki/Python_(programming_language)",
            ["https://en.wikipedia.org/wiki/Python_(programming_language)"],
        ),
        ("see (https://example.com/a) now", ["https://example.com/a"]),
        ("[the page](https://example.com/p)", ["https://example.com/p"]),
        ("(see https://example.com/a_(b)).", ["https://example.com/a_(b)"]),
        ("https://example.com/a_(b)),", ["https://example.com/a_(b)"]),
        ("https://example.com/a_(b)_(c)?", ["https://example.com/a_(b)_(c)"]),
        ("so: https://example.com/a, https://example.org/b.", ["https://example.com/a", "https://example.org/b"]),
        ("'https://example.com/a'", ["https://example.com/a"]),
    ],
)
def test_a_parenthesis_belongs_to_a_link_only_if_it_closes_one_in_the_link(text: str, urls: list[str]) -> None:
    assert LinkPreviewer.urls_in(text) == urls


async def test_direct_media_and_giphy_gifs_become_media_without_any_request() -> None:
    previews = Previews()

    media, cards = await previews.previewer.previews(
        "https://cdn.example/a.png https://giphy.com/gifs/cat-AbC123 https://cdn.example/c.txt https://cdn.example/b.mp4"
    )

    assert media == ["https://cdn.example/a.png", "https://media.giphy.com/media/AbC123/giphy.gif"]  # three links at most
    assert cards == []
    assert previews.fetched == ["https://cdn.example/c.txt"]  # only the page was asked for


async def test_a_page_becomes_a_card_and_a_page_without_a_title_or_with_media_does_not() -> None:
    previews = Previews(
        {
            "https://example.com/page": Page(
                "https://example.com/page", "Title", "About", "Site", "https://example.com/i.png"
            ),
            "https://example.com/empty": Page("https://example.com/empty", ""),
            "https://example.com/blob": Page("https://example.com/blob", media_kind="image"),
            "https://example.com/gone": None,
        }
    )

    media, cards = await previews.previewer.previews(
        "https://example.com/page https://example.com/empty https://example.com/blob"
    )

    assert media == ["https://example.com/blob"]
    assert _bare(cards) == [LinkCard("https://example.com/page", "Title", "link")]
    assert await previews.previewer.previews("https://example.com/gone") == ([], [])


HQ_THUMBNAIL = "https://img.youtube.com/vi/dQw4w9WgXcQ/hqdefault.jpg"


async def test_a_youtube_link_gets_the_title_of_the_video() -> None:
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    previews = Previews({url: Page(url, "Never Gonna Give You Up", "A song")})

    _, cards = await previews.previewer.previews(url)

    assert _bare(cards) == [
        LinkCard(url, "Never Gonna Give You Up", "youtube", HQ_THUMBNAIL)
    ]  # (no key: the thumbnail all have)


async def test_a_youtube_link_whose_page_cannot_be_read_still_says_what_it_is() -> None:
    url = "https://youtu.be/dQw4w9WgXcQ"
    previews = Previews({})

    _, cards = await previews.previewer.previews(url)

    assert _bare(cards) == [LinkCard(url, "YouTube", "youtube", HQ_THUMBNAIL)]


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
        ("https://www.youtube.com/@someone", "link"),  # (a channel is no video)
        ("https://clips.twitch.tv/abc", "twitch"),
        ("https://x.com/user/status/1", "x"),
        ("https://twitter.com/user/status/1", "x"),
        ("https://old.reddit.com/r/test", "reddit"),
        ("https://github.com/owner/repo", "github"),
        ("https://open.spotify.com/track/abc", "spotify"),
        ("https://de.wikipedia.org/wiki/Test", "wikipedia"),
        ("https://store.steampowered.com/app/10", "steam"),
        ("https://vm.tiktok.com/abc", "tiktok"),
        ("https://music.apple.com/de/album/x", "apple_music"),
        ("https://www.apple.com/de/", "link"),  # (only Apple Music has a kind of its own, not the whole of apple.com)
        ("https://example.com/page", "link"),
        ("not a link", "link"),
        ("", "link"),  # (no host at all)
    ],
)
def test_the_kind_of_a_site_is_told_by_its_domain(url: str, kind: str) -> None:
    assert site_kind(url) == kind


@pytest.mark.parametrize("error", [aiohttp.ClientError(), OSError("no public address"), TimeoutError(), ValueError("bad")])
async def test_a_page_that_cannot_be_fetched_is_no_error(error: BaseException) -> None:
    previews = Previews({"https://example.com/page": error})

    assert await previews.previewer.previews("https://example.com/page") == ([], [])


async def test_a_link_that_is_not_allowed_is_not_fetched() -> None:
    previews = Previews()

    assert await previews.previewer.previews("https://grabify.link/x https://bit.ly/y") == ([], [])
    assert previews.fetched == []


async def test_a_preview_that_takes_too_long_is_left_out_and_the_others_are_not_held_back() -> None:
    async def fetch(url: str) -> Page | None:
        if "slow" in url:
            await asyncio.sleep(5)
        return Page(url, "Title")

    previewer = LinkPreviewer(LinkSafety(), fetch=fetch, timeout=0.05)

    _, cards = await previewer.previews("https://slow.example/a https://fast.example/b")

    assert [card.url for card in cards] == ["https://fast.example/b"]


async def test_a_link_that_was_looked_at_lately_is_not_fetched_again_until_the_cache_runs_out() -> None:
    previews = Previews({"https://example.com/page": Page("https://example.com/page", "Title")})

    await previews.previewer.previews("https://example.com/page")
    await previews.previewer.previews("https://example.com/page")
    assert previews.fetched == ["https://example.com/page"]

    previews.clock.advance(LINK_CACHE_SECONDS + 1)
    await previews.previewer.previews("https://example.com/page")
    assert len(previews.fetched) == 2


# noinspection PyUnresolvedReferences
async def test_the_cache_does_not_grow_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(links_module, "LINK_CACHE_SIZE", 2)
    previews = Previews()

    for number in range(5):
        await previews.previewer.previews(f"https://example.com/{number}")

    assert len(previews.previewer._cache) == 2


async def test_the_step_adds_media_cards_and_the_media_to_remember_to_the_draft() -> None:
    previews = Previews({"https://example.com/page": Page("https://example.com/page", "Title")})
    draft = Draft("text")

    await previews.previewer.step(make_message(content="https://cdn.example/a.png https://example.com/page"), CONFIG, draft)

    assert draft.media_urls == ["https://cdn.example/a.png"]
    assert draft.attachments == [{"kind": "url", "source": "link", "url": "https://cdn.example/a.png"}]
    assert [card.title for card in draft.cards] == ["Title"]  # type: ignore[union-attr]


KLIPY = "https://klipy.com/gifs/nichts-nix"
KLIPY_GIF = "https://static.klipy.com/ii/a/b/c/nichts-nix.gif"


def _embed(**fields: Any) -> Embed:
    """What Discord makes of a link: an embed of the message."""
    return Embed.from_dict({"url": KLIPY, "type": "gifv", **fields})


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"video": {"url": "https://x.example/a.mp4"}, "thumbnail": {"url": KLIPY_GIF}}, KLIPY_GIF),  # a GIF is first
        ({"image": {"url": "https://x.example/a.png"}, "video": {"url": KLIPY_GIF}}, KLIPY_GIF),  # (whatever part has it)
        ({"type": "rich", "image": {"url": "https://x.example/a.WEBP"}}, "https://x.example/a.WEBP"),
        ({"type": "image", "thumbnail": {"url": "https://x.example/pic?size=1"}}, "https://x.example/pic?size=1"),
        ({"video": {"url": "https://x.example/a.mp4"}, "image": {"url": "https://x.example/pic"}}, "https://x.example/pic"),
        ({"type": "rich", "image": {"url": "https://x.example/pic"}}, None),  # no GIF, no image address, no GIF embed
        ({"video": {"url": "https://x.example/a.mp4"}}, None),  # a video cannot be the picture of an embed
        ({}, None),
    ],
)
def test_the_picture_discord_found_behind_a_link_is_a_gif_first(fields: dict[str, Any], expected: str | None) -> None:
    assert embed_picture(_embed(**fields)) == expected


async def test_a_gif_that_discord_found_behind_a_link_is_used_as_a_picture_without_any_waiting() -> None:
    previews = Previews()  # (the site keeps the bot out: nothing is found by the previewer itself)
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    previews.previewer._sleep = sleep
    draft = Draft("text")
    message = make_message(content=KLIPY, embeds=[_embed(url=KLIPY + "/", thumbnail={"url": KLIPY_GIF})])

    await previews.previewer.step(message, CONFIG, draft)

    assert draft.media_urls == [KLIPY_GIF]
    assert draft.attachments == [{"kind": "url", "source": "link", "url": KLIPY_GIF}]
    assert (draft.cards, sleeps) == ([], [])
    assert await previews.previewer.previews(KLIPY) == ([KLIPY_GIF], [])  # an edit of the text finds it again
    assert previews.fetched == [KLIPY]  # (the page was asked for once, with no answer)


async def test_the_embeds_of_a_klipy_link_are_waited_for_because_discord_adds_them_a_moment_later() -> None:
    previews = Previews()
    message = make_message(content=f"look {KLIPY}")
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 3:
            message.embeds.append(_embed(thumbnail={"url": KLIPY_GIF}))  # (the message was updated in place)

    previews.previewer._sleep = sleep
    draft = Draft("text")

    await previews.previewer.step(message, CONFIG, draft)

    assert draft.media_urls == [KLIPY_GIF]
    assert len(sleeps) == 3


async def test_the_wait_for_the_embeds_of_a_klipy_link_has_an_end(caplog: pytest.LogCaptureFixture) -> None:
    previews = Previews()
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    previews.previewer._sleep = sleep
    draft = Draft("text")

    with caplog.at_level(logging.INFO, logger="discord"):
        await previews.previewer.step(make_message(content=KLIPY), CONFIG, draft)

    assert (draft.media_urls, draft.cards) == ([], [])
    assert LINK_EMBED_WAIT_SECONDS <= sum(sleeps) < LINK_EMBED_WAIT_SECONDS + 0.2
    assert f"Discord found no preview behind {KLIPY}" in caplog.text


async def test_an_embed_with_nothing_in_it_is_not_waited_for_but_noted(caplog: pytest.LogCaptureFixture) -> None:
    previews = Previews()
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    previews.previewer._sleep = sleep
    draft = Draft("text")
    empty = [_embed(video={"url": "https://x.example/a.mp4"})]

    with caplog.at_level(logging.INFO, logger="discord"):
        await previews.previewer.step(make_message(content=KLIPY, embeds=empty), CONFIG, draft)

    assert (draft.media_urls, draft.cards, sleeps) == ([], [], [])
    assert "('gifv', 'https://klipy.com/gifs/nichts-nix', False, False, False)" in caplog.text  # what it did send


async def test_the_embeds_of_any_other_link_are_not_waited_for_and_never_double_a_preview() -> None:
    page = "https://example.com/page"
    other = "https://example.org/gif"
    previews = Previews({page: Page(page, "Title")})
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    previews.previewer._sleep = sleep
    draft = Draft("text")
    message = make_message(
        content=f"{page} {other} https://cdn.example/a.gif",
        embeds=[
            _embed(url=page, thumbnail={"url": "https://example.com/i.gif"}),  # the previewer made a card of it already
            _embed(url="https://cdn.example/a.gif", thumbnail={"url": "https://cdn.example/b.gif"}),  # ... and media of this
            _embed(url="https://other.example/", thumbnail={"url": "https://x.example/c.gif"}),  # not a link of the text
        ],
    )

    await previews.previewer.step(message, CONFIG, draft)

    assert draft.media_urls == ["https://cdn.example/a.gif"]
    assert [card.url for card in draft.cards] == [page]
    assert sleeps == []  # (nothing is known about the third link: it was not waited for)


async def test_a_picture_from_a_site_that_may_not_be_looked_at_is_not_used() -> None:
    previews = Previews()
    message = make_message(content=KLIPY, embeds=[_embed(thumbnail={"url": "https://grabify.link/a.gif"})])
    draft = Draft("text")

    await previews.previewer.step(message, CONFIG, draft)

    assert draft.media_urls == []


VIDEO = "dQw4w9WgXcQ"
YOUTUBE = f"https://www.youtube.com/watch?v={VIDEO}"
API_ANSWER = {
    "items": [
        {
            "snippet": {
                "title": "  Never Gonna   Give You Up  ",
                "thumbnails": {
                    "default": {"url": "https://i.ytimg.com/vi/x/default.jpg"},
                    "high": {"url": "https://i.ytimg.com/vi/x/hqdefault.jpg"},
                    "maxres": {"url": "https://i.ytimg.com/vi/x/maxresdefault.jpg"},
                },
            }
        }
    ]
}


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (API_ANSWER, YouTubeVideo("Never Gonna Give You Up", "https://i.ytimg.com/vi/x/maxresdefault.jpg")),
        (
            {"items": [{"snippet": {"title": "T", "thumbnails": {"medium": {"url": "m"}, "default": {"url": "d"}}}}]},
            YouTubeVideo("T", "m"),
        ),
        ({"items": [{"snippet": {"title": "T"}}]}, YouTubeVideo("T", None)),
        ({"items": []}, None),  # a video that is private, deleted or unknown
        ({"items": [{"snippet": {"title": "  "}}]}, None),
        ({"items": [{"snippet": {}}]}, None),
        ({"error": {"code": 403}}, None),
        ([], None),
        (None, None),
    ],
)
def test_the_answer_of_the_youtube_api_gives_the_title_and_the_biggest_thumbnail(
    data: object, expected: YouTubeVideo | None
) -> None:
    assert parse_youtube(data) == expected


class ApiSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.requests: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append((url, kwargs["params"]))
        return self.response


async def test_a_video_is_asked_for_by_its_id_with_the_key_and_nothing_else_than_what_is_needed() -> None:
    session = ApiSession(FakeResponse(200, {}, json.dumps(API_ANSWER).encode()))

    video = await fetch_youtube(session, VIDEO, "SECRET")  # type: ignore[arg-type]

    assert video == YouTubeVideo("Never Gonna Give You Up", "https://i.ytimg.com/vi/x/maxresdefault.jpg")
    ((url, parameters),) = session.requests
    assert url == "https://www.googleapis.com/youtube/v3/videos"
    assert parameters == {
        "part": "snippet",
        "id": VIDEO,
        "key": "SECRET",
        "fields": "items(snippet(title,thumbnails,channelTitle))",
    }


@pytest.mark.parametrize(
    "response", [FakeResponse(403, {}, b"{}"), FakeResponse(500, {}, b""), FakeResponse(200, {}, b"{}")]
)
async def test_a_refusal_or_an_empty_answer_of_the_api_gives_nothing(response: FakeResponse) -> None:
    assert await fetch_youtube(ApiSession(response), VIDEO, "SECRET") is None  # type: ignore[arg-type]


async def test_a_youtube_video_gets_its_title_and_thumbnail_from_the_api_and_is_not_looked_for_at_discord() -> None:
    asked: list[str] = []

    async def api(video_id: str) -> YouTubeVideo | None:
        asked.append(video_id)
        return YouTubeVideo("The Real Title", "https://i.ytimg.com/vi/x/maxresdefault.jpg")

    previews = Previews({YOUTUBE: Page(YOUTUBE, "YouTube")}, youtube=api)
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    previews.previewer._sleep = sleep
    draft = Draft("text")

    await previews.previewer.step(make_message(content=YOUTUBE), CONFIG, draft)

    assert _bare(draft.cards) == [
        LinkCard(YOUTUBE, "The Real Title", "youtube", "https://i.ytimg.com/vi/x/maxresdefault.jpg", True)
    ]
    assert (asked, sleeps, previews.fetched) == ([VIDEO], [], [])  # (nothing else was asked, nothing waited for)


@pytest.mark.parametrize("api", [None, "empty", "crash"])
async def test_a_youtube_video_that_the_api_cannot_tell_falls_back_to_the_page_and_then_discords_title(
    api: str | None,
) -> None:
    async def asked(_video_id: str) -> YouTubeVideo | None:
        if api == "crash":
            raise aiohttp.ClientError
        return None

    previews = Previews({YOUTUBE: Page(YOUTUBE, "YouTube")}, youtube=None if api is None else asked)
    embed = Embed.from_dict(
        {
            "type": "video",
            "url": YOUTUBE,
            "title": "Title from Discord",
            "thumbnail": {"url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg"},
        }
    )
    draft = Draft("text")

    await previews.previewer.step(make_message(content=YOUTUBE, embeds=[embed]), CONFIG, draft)

    assert _bare(draft.cards) == [
        LinkCard(YOUTUBE, "Title from Discord", "youtube", "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg")
    ]


@pytest.mark.parametrize(
    ("fields", "title"),
    [
        ({"title": "Repo title"}, "Repo title"),
        ({"title": " ", "author": {"name": "Alice (@alice)"}, "description": "Hello world"}, "Alice (@alice): Hello world"),
        ({"author": {"name": "Alice (@alice)"}}, "Alice (@alice)"),
        ({"description": "Only text"}, "Only text"),
        ({}, None),
    ],
)
def test_the_title_discord_gives_a_link_is_its_title_or_the_author_and_the_text(
    fields: dict[str, Any], title: str | None
) -> None:
    assert embed_title(Embed.from_dict({"type": "rich", **fields})) == title


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("https://www.example.com/a/", "https://example.com/a", True),
        ("https://example.com/a?x=1", "https://example.com/a?x=2", False),
        ("https://twitter.com/user/status/1", "https://x.com/user/status/1", True),
        ("https://m.example.com/a", "https://example.com/a", True),
        ("https://www.youtube.com/watch?v=abc", "https://youtu.be/abc", True),
        ("https://www.youtube.com/watch?v=abc&t=5", "https://www.youtube.com/watch?v=abc", True),
        ("https://www.youtube.com/watch?v=abc", "https://www.youtube.com/watch?v=def", False),
        ("https://www.youtube.com/watch?v=abc", "https://example.com/watch?v=abc", False),
        ("https://example.com/a", "", False),
    ],
)
def test_two_addresses_are_the_same_link_for_a_preview_in_spite_of_small_differences(
    first: str, second: str, same: bool
) -> None:
    assert same_link(first, second) is same


async def _step(previews: Previews, message: Any) -> Draft:
    async def sleep(seconds: float) -> None:
        previews.slept.append(seconds)
        if previews.late is not None and len(previews.slept) == 2:
            message.embeds.append(previews.late)

    previews.slept.clear()
    previews.previewer._sleep = sleep
    draft = Draft("text")
    await previews.previewer.step(message, CONFIG, draft)
    return draft


GITHUB = "https://github.com/Rapptz/discord.py"
X_POST = "https://x.com/user/status/1"


async def test_a_known_site_gets_the_title_discord_found_instead_of_the_generic_one_of_its_page() -> None:
    previews = Previews({X_POST: Page(X_POST, "X"), GITHUB: Page(GITHUB, "GitHub")})
    previews.late = None
    embeds = [
        Embed.from_dict({"type": "rich", "url": GITHUB, "title": "GitHub - Rapptz/discord.py: an API wrapper"}),
        Embed.from_dict({"type": "rich", "url": X_POST, "author": {"name": "Alice (@alice)"}, "description": "A post"}),
    ]

    draft = await _step(previews, make_message(content=f"{GITHUB} {X_POST}", embeds=embeds))

    assert _bare(draft.cards) == [
        LinkCard(GITHUB, "GitHub - Rapptz/discord.py: an API wrapper", "github"),
        LinkCard(X_POST, "Alice (@alice): A post", "x"),
    ]
    assert previews.slept == []  # (the embeds were there)


async def test_the_embed_of_a_known_site_is_waited_for_and_what_the_fetch_found_is_the_fallback() -> None:
    previews = Previews({GITHUB: Page(GITHUB, "Title of the page")})
    previews.late = Embed.from_dict({"type": "rich", "url": GITHUB, "title": "Title from Discord"})

    arrives = await _step(previews, make_message(content=GITHUB))
    never = Previews({GITHUB: Page(GITHUB, "Title of the page")})
    never.late = None
    stays = await _step(never, make_message(content=GITHUB))

    assert _bare(arrives.cards) == [LinkCard(GITHUB, "Title from Discord", "github")]
    assert len(previews.slept) == 2
    assert _bare(stays.cards) == [LinkCard(GITHUB, "Title of the page", "github")]  # (what the page said, after the wait)
    assert sum(never.slept) >= LINK_EMBED_WAIT_SECONDS


async def test_a_link_the_fetch_found_nothing_for_gets_a_card_from_discord_but_a_link_it_found_a_title_for_keeps_it() -> (
    None
):
    nothing, found = "https://blocked.example/post", "https://fine.example/post"
    previews = Previews({found: Page(found, "Own title")})
    previews.late = None
    embeds = [
        Embed.from_dict({"type": "link", "url": nothing, "title": "Title from Discord"}),
        Embed.from_dict({"type": "link", "url": found, "title": "Other title from Discord"}),
    ]

    draft = await _step(previews, make_message(content=f"{nothing} {found}", embeds=embeds))

    assert _bare(draft.cards) == [LinkCard(nothing, "Title from Discord", "link"), LinkCard(found, "Own title", "link")]
    assert previews.slept == []  # (an unknown site is never waited for)
    media, cards = await previews.previewer.previews(nothing)  # (an edit)
    assert (media, _bare(cards)) == ([], [LinkCard(nothing, "Title from Discord", "link")])


async def test_a_message_with_one_link_and_one_embed_pairs_them_even_if_the_addresses_differ() -> None:
    link = "https://short.example/abc"
    previews = Previews({})
    previews.late = None
    embed = Embed.from_dict({"type": "link", "url": "https://long.example/the/real/page", "title": "The page"})

    draft = await _step(previews, make_message(content=link, embeds=[embed]))
    two = await _step(Previews({}), make_message(content=f"{link} https://other.example/x", embeds=[embed]))

    assert _bare(draft.cards) == [LinkCard(link, "The page", "link")]
    assert two.cards == []  # (two links: nobody tells which one the embed belongs to)


async def test_an_embed_with_nothing_to_show_or_a_picture_from_a_bad_site_gives_no_card_and_no_picture() -> None:
    previews = Previews({})
    previews.late = None
    link = "https://blocked.example/post"
    empty = Embed.from_dict({"type": "link", "url": link})
    bad = Embed.from_dict({"type": "gifv", "url": KLIPY, "thumbnail": {"url": "https://grabify.link/a.gif"}})

    draft = await _step(previews, make_message(content=f"{link} {KLIPY}", embeds=[empty, bad]))

    assert (draft.cards, draft.media_urls) == ([], [])


WIKI = "https://en.wikipedia.org/wiki/Python_(programming_language)"
WIKI_COMPONENTS = [
    {
        "type": 17,
        "components": [
            {"type": 10, "content": "-# Wikipedia"},
            {
                "type": 9,
                "components": [
                    {"type": 10, "content": "## **[Python](https://x.example)** (programming language)"},
                    {"type": 10, "content": "Python is a high-level, general-purpose language."},
                ],
                "accessory": {"type": 11, "media": {"url": "https://upload.wikimedia.org/python.png"}},
            },
            {"type": 12, "items": [{"media": {"url": "https://upload.wikimedia.org/second.gif"}}, {"description": "x"}]},
            {"type": 14},
            {"type": 1, "components": [{"type": 2, "style": 5, "label": "Open", "url": "https://x.example"}]},
        ],
    }
]


@pytest.mark.parametrize(
    ("components", "expected"),
    [
        (WIKI_COMPONENTS, EmbedInfo("Python (programming language)", "https://upload.wikimedia.org/python.png", False)),
        (
            [{"type": 10, "content": "First line\nSecond line"}],
            EmbedInfo("First line", None, False),
        ),  # no heading: the first line
        ([{"type": 10, "content": "**Bold** and __more__"}], EmbedInfo("Bold and more", None, False)),
        (
            [{"type": 17, "components": [{"type": 11, "media": {"url": "https://x.example/a.GIF"}}]}],
            EmbedInfo(None, "https://x.example/a.GIF", True),
        ),
        ([{"type": 10, "content": "-# Small label\n-# Another"}], EmbedInfo("Small label", None, False)),  # (only that)
        ([{"type": 10, "content": "-# Label\nThe text"}], EmbedInfo("The text", None, False)),  # (a label is no title)
        ([{"type": 10, "content": "   "}], None),
        ([{"type": 14}, {"type": 1}], None),
        ([], None),
        (None, None),
        ("nonsense", None),
        ([{"type": 12, "items": ["not a dict", {"media": "no dict"}, {"media": {"url": ""}}]}], None),
    ],
)
def test_the_title_and_the_picture_of_a_link_preview_built_from_components(
    components: object, expected: EmbedInfo | None
) -> None:
    assert parse_component_embed(components) == expected


def _components_embed(url: str = WIKI) -> Embed:
    return Embed.from_dict({"type": "components", "url": url})


async def test_a_link_preview_built_from_components_is_read_from_the_embeds_as_discord_sent_them() -> None:
    asked: list[int] = []
    other = "https://de.wikipedia.org/wiki/Discord"

    async def raw(message: Any) -> list[dict[str, Any]]:
        asked.append(message.id)
        return [
            {"type": "link", "url": "https://x.example"},
            {"type": "components", "url": WIKI, "components": WIKI_COMPONENTS},
            {"type": "components", "url": other, "components": [{"type": 10, "content": "# Discord"}]},
        ]

    previews = Previews({}, raw_embeds=raw)
    embeds = [_components_embed(), _components_embed(other)]

    draft = await _step(previews, make_message(content=f"{WIKI} {other}", embeds=embeds))

    assert _bare(draft.cards) == [
        LinkCard(WIKI, "Python (programming language)", "wikipedia"),
        LinkCard(other, "Discord", "wikipedia"),
    ]
    assert asked == [777]  # (once for the whole message)


async def test_a_link_preview_built_from_components_that_cannot_be_read_leaves_what_the_page_said() -> None:
    page: dict[str, Page | BaseException | None] = {WIKI: Page(WIKI, "Title of the page")}

    async def nothing(_message: Any) -> list[dict[str, Any]]:
        return []

    async def other(_message: Any) -> list[dict[str, Any]]:
        return [{"type": "components", "url": "https://elsewhere.example", "components": WIKI_COMPONENTS}]

    for raw in (None, nothing, other):
        previews = Previews(page, raw_embeds=raw)

        draft = await _step(previews, make_message(content=WIKI, embeds=[_components_embed()]))

        assert _bare(draft.cards) == [LinkCard(WIKI, "Title of the page", "wikipedia")]


async def test_the_picture_of_a_link_preview_built_from_components_is_looked_at_by_the_link_protection() -> None:
    async def raw(_message: Any) -> list[dict[str, Any]]:
        bad = [{"type": 11, "media": {"url": "https://grabify.link/a.gif"}}, {"type": 10, "content": "# Title"}]
        return [{"type": "components", "url": KLIPY, "components": bad}]

    previews = Previews({}, raw_embeds=raw)

    draft = await _step(previews, make_message(content=KLIPY, embeds=[_components_embed(KLIPY)]))

    assert (draft.media_urls, draft.cards) == ([], [LinkCard(KLIPY, "Title", "link")])  # (a card, and not the picture)


async def test_the_embeds_of_a_message_are_asked_for_as_discord_sent_them_and_a_failure_is_no_embed() -> None:
    client = MagicMock()
    client.http.get_message = AsyncMock(return_value={"embeds": [{"type": "components", "url": WIKI}]})
    message = SimpleNamespace(id=5, channel=SimpleNamespace(id=7))

    assert await raw_embeds_of(client)(message) == [{"type": "components", "url": WIKI}]  # type: ignore[arg-type]
    client.http.get_message.assert_awaited_once_with(7, 5)

    client.http.get_message.return_value = {}
    assert await raw_embeds_of(client)(message) == []  # type: ignore[arg-type]
    client.http.get_message.side_effect = NotFound(MagicMock(status=404), "gone")
    assert await raw_embeds_of(client)(message) == []  # type: ignore[arg-type]
    client.http.get_message.side_effect = TimeoutError
    assert await raw_embeds_of(client)(message) == []  # type: ignore[arg-type]


# noinspection PyUnresolvedReferences
async def test_the_network_session_is_made_once_with_the_safe_resolver_and_closed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetched = AsyncMock(return_value=Page("https://example.com/", "Title"))
    monkeypatch.setattr(links_module, "fetch_page", fetched)
    previewer = LinkPreviewer(LinkSafety())

    first = await previewer._network_fetch("https://example.com/")
    session = previewer._session
    await previewer._network_fetch("https://example.com/")

    assert first is not None
    assert previewer._session is session
    assert isinstance(session, aiohttp.ClientSession)
    assert isinstance(session.connector._resolver, SafeResolver)  # type: ignore[union-attr]
    assert fetched.await_count == 2

    await previewer.close()
    await previewer.close()  # closing twice is fine
    assert previewer._session is None
    assert session.closed


# noinspection PyUnresolvedReferences
async def test_the_api_of_youtube_is_asked_through_the_same_safe_session_with_the_key_of_the_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = AsyncMock(return_value=YouTubeVideo("Title", None))
    monkeypatch.setattr(links_module, "fetch_youtube", asked)
    previewer = LinkPreviewer(LinkSafety(), youtube_key="KEY")

    video = await previewer._network_youtube("abc")

    assert video == YouTubeVideo("Title", None)
    asked.assert_awaited_once_with(previewer._session, "abc", "KEY")
    await previewer.close()


#
#                                       INVITES
#


def _invite(code: str = "abc", *, guild: Any = "default", members: int | None = 1500, online: int | None = 120) -> Any:
    if guild == "default":
        icon = SimpleNamespace(replace=lambda **_: SimpleNamespace(url="https://cdn/i.png"))
        guild = SimpleNamespace(id=42, name="Cool Server", description="We are cool", icon=icon)
    return SimpleNamespace(code=code, guild=guild, approximate_member_count=members, approximate_presence_count=online)


def _cards(invite: Any = None, **options: Any) -> tuple[InviteCards, MagicMock, ManualClock]:
    clock = ManualClock()
    client = MagicMock()
    if isinstance(invite, BaseException):
        client.fetch_invite = AsyncMock(side_effect=invite)
    else:
        client.fetch_invite = AsyncMock(return_value=invite or _invite())
    return InviteCards(client, clock=clock, **options), client, clock


def test_the_invite_codes_of_a_text() -> None:
    text = "join discord.gg/abc or https://discord.com/invite/def-ghi, www.discordapp.com/invite/abc and discord.gg/xyz"

    assert InviteCards.codes_in(text) == ["abc", "def-ghi"]  # no duplicates, at most two
    assert InviteCards.codes_in("no invites, https://discord.com/channels/1/2/3") == []


async def test_an_invite_becomes_a_card_of_the_server_behind_it() -> None:
    cards, client, _ = _cards()

    (card,) = await cards.cards_for("discord.gg/abc", 5)

    made: int = 1420070400  # (the server with the ID 42 is as old as Discord)
    assert card == InviteCard("https://discord.gg/abc", "Cool Server", 1500, 120, "https://cdn/i.png", made)
    client.fetch_invite.assert_awaited_once_with("abc", with_counts=True)


async def test_the_step_puts_the_cards_into_the_draft() -> None:
    cards, _, _ = _cards()
    draft = Draft("x")

    await cards.step(make_message(content="join discord.gg/abc"), CONFIG, draft)

    assert [card.name for card in draft.cards] == ["Cool Server"]  # type: ignore[union-attr]


async def test_an_invite_that_was_looked_up_lately_comes_from_the_cache_even_for_another_user() -> None:
    cards, client, clock = _cards()

    await cards.cards_for("discord.gg/abc", 5)
    await cards.cards_for("discord.gg/abc", 6)
    assert client.fetch_invite.await_count == 1

    clock.advance(10_000)
    await cards.cards_for("discord.gg/abc", 7)
    assert reread(client.fetch_invite).await_count == 2


async def test_an_invite_that_does_not_work_is_remembered_for_a_shorter_time() -> None:
    cards, client, clock = _cards(NotFound(SimpleNamespace(status=404, reason="x"), "unknown"))

    assert await cards.cards_for("discord.gg/dead", 5) == ()
    assert await cards.cards_for("discord.gg/dead", 6) == ()
    assert client.fetch_invite.await_count == 1

    clock.advance(400)
    await cards.cards_for("discord.gg/dead", 7)
    assert reread(client.fetch_invite).await_count == 2


async def test_a_failing_lookup_is_not_remembered_and_is_no_error() -> None:
    cards, client, clock = _cards(HTTPException(SimpleNamespace(status=500, reason="x"), "boom"))

    assert await cards.cards_for("discord.gg/abc", 5) == ()
    clock.advance(10)
    assert await cards.cards_for("discord.gg/abc", 5) == ()

    assert client.fetch_invite.await_count == 2


async def test_a_user_can_make_the_bot_look_up_new_invites_only_every_few_seconds() -> None:
    cards, client, clock = _cards()

    assert len(await cards.cards_for("discord.gg/aaa", 5)) == 1
    assert await cards.cards_for("discord.gg/bbb", 5) == ()  # too soon after the last lookup of this user
    assert len(await cards.cards_for("discord.gg/aaa", 5)) == 1  # known invites cost nothing
    clock.advance(6)
    assert len(await cards.cards_for("discord.gg/bbb", 5)) == 1

    assert client.fetch_invite.await_count == 2


async def test_a_server_that_is_not_promoted_gets_no_card_and_an_invite_without_a_server_neither() -> None:
    cards, _, _ = _cards()
    cards.filters.append(lambda guild_id: guild_id != 42)
    assert await cards.cards_for("discord.gg/abc", 5) == ()

    plain, _, _ = _cards(_invite(guild=None))
    assert await plain.cards_for("discord.gg/abc", 5) == ()


async def test_an_invite_with_little_information_still_gets_a_card() -> None:
    bare = _invite("xyz", guild=SimpleNamespace(), members=None, online=None)
    cards, _, _ = _cards(bare)

    (card,) = await cards.cards_for("discord.gg/xyz", 5)

    assert (card.name, card.members, card.online) == ("xyz", None, None)


# noinspection PyUnresolvedReferences
async def test_the_invite_cache_does_not_grow_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    from features.global_chat.previews import invite_cards

    monkeypatch.setattr(invite_cards, "LINK_CACHE_SIZE", 2)
    cards, _, clock = _cards()

    for number in range(5):
        await cards.cards_for(f"discord.gg/code{number}", 5)
        clock.advance(10)

    assert len(cards._cache) == 2


#
#                                       THE LOOKS OF THE PREVIEWS
#


@pytest.mark.parametrize(
    ("colour", "number"),
    [("#24292F", 0x24292F), ("#fa0", 0xFFAA00), ("red", None), ("#12345", None), ("", None)],
)
def test_the_colour_a_page_names_for_itself(colour: str, number: int | None) -> None:
    page = parse_page("https://example.com/", f"<head><meta name='theme-color' content='{colour}'></head>")

    assert page.colour == number


@pytest.mark.parametrize(
    ("meta", "large"),
    [
        ("name='twitter:card' content='summary_large_image'", True),
        ("property='og:type' content='video.other'", True),
        ("name='twitter:card' content='summary'", False),
    ],
)
def test_a_page_may_want_its_picture_large(meta: str, large: bool) -> None:
    assert parse_page("https://example.com/", f"<head><meta {meta}></head>").large_image is large


def test_the_answer_of_the_youtube_api_names_the_channel() -> None:
    video = parse_youtube({"items": [{"snippet": {"title": "T", "channelTitle": " Rick   Astley "}}]})

    assert video == YouTubeVideo("T", None, "Rick Astley")


async def test_the_card_of_a_page_knows_how_its_preview_looks() -> None:
    url = "https://example.com/page"
    page = Page(url, "Title", "About", "Site", "https://example.com/i.png", colour=1, large_image=True)

    _, (card,) = await Previews({url: page}).previewer.previews(url)

    assert card.look == LinkLook("Site", "", "Title", "About", "https://example.com/i.png", True, 1)


async def test_a_picture_of_a_page_from_a_bad_site_is_left_out_of_its_look() -> None:
    url = "https://example.com/page"

    _, (card,) = await Previews({url: Page(url, "Title", image="https://grabify.link/a.png")}).previewer.previews(url)

    assert card.look is not None and card.look.picture is None


async def test_the_card_of_a_video_looks_like_the_one_of_youtube() -> None:
    async def api(_video_id: str) -> YouTubeVideo | None:
        return YouTubeVideo("The Real Title", None, "The Channel")

    _, (card,) = await Previews({}, youtube=api).previewer.previews(YOUTUBE)
    _, (guessed,) = await Previews({}).previewer.previews(YOUTUBE)

    assert card.look == LinkLook(
        "YouTube", "The Channel", "The Real Title", picture=HQ_THUMBNAIL, large=True, colour=LINK_YOUTUBE_COLOUR
    )
    assert guessed.look == LinkLook("YouTube", "", "YouTube", picture=HQ_THUMBNAIL, large=True, colour=LINK_YOUTUBE_COLOUR)


def test_what_the_embed_of_discord_shows() -> None:
    post = Embed.from_dict(
        {
            "type": "rich",
            "color": 123,
            "author": {"name": "Alice (@alice)"},
            "description": " A post ",
            "footer": {"text": "X"},
            "image": {"url": "https://cdn/i.png"},
        }
    )
    video = Embed.from_dict(
        {
            "type": "video",
            "provider": {"name": "YouTube"},
            "title": "T",
            "description": "not shown below a video",
            "thumbnail": {"url": "https://cdn/t.png"},
        }
    )

    assert embed_look(post) == LinkLook("X", "Alice (@alice)", "", "A post", "https://cdn/i.png", True, 123)
    assert embed_look(video) == LinkLook("YouTube", "", "T", "", "https://cdn/t.png", True, None)


async def test_the_preview_of_discord_is_the_original_and_the_page_fills_in() -> None:
    page = Page(GITHUB, "Title of the page", "About", "GitHub", "https://example.com/i.png", colour=1)
    previews = Previews({GITHUB: page, X_POST: Page(X_POST, "X", "x.com", "X (formerly Twitter)")})
    embeds = [
        Embed.from_dict({"type": "rich", "url": GITHUB, "title": "Title from Discord", "color": 2}),
        Embed.from_dict({"type": "rich", "url": X_POST, "author": {"name": "Alice"}, "description": "A post"}),
    ]

    draft = await _step(previews, make_message(content=f"{GITHUB} {X_POST}", embeds=embeds))

    looks = [card.look for card in draft.cards if isinstance(card, LinkCard)]
    assert looks == [
        LinkLook("GitHub", "", "Title from Discord", "About", "https://example.com/i.png", False, 2),
        # (a post has an author and no title: the generic title of its page is not taken)
        LinkLook("X (formerly Twitter)", "Alice", "", "A post"),
    ]


async def test_a_card_discord_alone_knows_about_looks_like_its_embed_without_a_bad_picture() -> None:
    link = "https://blocked.example/post"
    embed = Embed.from_dict({"type": "link", "url": link, "title": "T", "thumbnail": {"url": "https://grabify.link/a.png"}})

    draft = await _step(Previews({}), make_message(content=link, embeds=[embed]))

    (card,) = draft.cards
    assert isinstance(card, LinkCard) and card.look == LinkLook(title="T")


TENOR = "https://tenor.com/view/no-gif-27679658"


async def test_the_page_of_a_gif_that_names_its_gif_is_shown_as_that_picture() -> None:
    gif = "https://media1.tenor.com/m/x/no-gif.gif"

    media, cards = await Previews({TENOR: Page(TENOR, "No GIF", image=gif)}).previewer.previews(TENOR)

    assert (media, cards) == ([gif], [])


@pytest.mark.parametrize(
    ("url", "image"),
    [
        (TENOR, "https://media1.tenor.com/m/x/still.png"),
        (TENOR, "https://grabify.link/a.gif"),
        (TENOR, None),
        ("https://example.com/page", "https://example.com/moving.gif"),
    ],
    ids=["no GIF", "from a bad site", "no picture", "no GIF site"],
)
async def test_any_other_page_with_a_picture_stays_a_card(url: str, image: str | None) -> None:
    media, cards = await Previews({url: Page(url, "Title", image=image)}).previewer.previews(url)

    assert media == [] and _bare(cards) == [LinkCard(url, "Title", "link")]
