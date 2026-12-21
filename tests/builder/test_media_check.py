import asyncio
import inspect
import logging
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from discord import HTTPException, TextStyle

from core.discord_api.limits import MAX_EMBED_URL
from core.enums.language import SupportedLanguage
from core.i18n.catalog import CATALOG
from features.global_chat.previews.pages import SafeResolver
from features.misc.builder import media_check
from features.misc.builder.media_check import (
    HEAD_BYTES,
    IMAGE_MAX_BYTES,
    MAX_LINKS_LENGTH,
    MAX_REDIRECTS,
    MEGABYTE,
    VIDEO_MAX_BYTES,
    MediaCheckError,
    MediaHead,
    MediaPick,
    detect_media_type,
    fetch_head,
    judge,
    link_field,
    read_head,
    rejected_text,
    screen_media,
    upload_hint,
    verify_media,
)
from tests.interactive.screen_support import LANGUAGE, make_interaction
from tests.media_support import BMP, DOCUMENT, GIF, JPEG, MP4, PNG, WEBM, WEBP, an_upload, discord_refusal

GERMAN = SupportedLanguage.GERMAN
LINK = "https://i.imgur.com/yed5Zfk.png"


def _error(call: Any) -> MediaCheckError:
    """The `MediaCheckError` a call raises."""
    with pytest.raises(MediaCheckError) as raised:
        call()
    return raised.value


def _refusal(*, uploads: tuple[MagicMock, ...] = (), links: str = "", **options: Any) -> MediaCheckError:
    """The error `screen_media` raises for what it was given."""
    return _error(lambda: screen_media(uploads, links, **options))


# ------------------------------------------------------------------ what a file is, by its first bytes


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (GIF, "image/gif"),
        (WEBP, "image/webp"),
        (BMP, "image/bmp"),
        (MP4, "video/mp4"),
        (WEBM, "video/webm"),
        (b"\x00\x00\x00\x1cftypavif" + bytes(40), "image/avif"),
        (DOCUMENT, None),
        (b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", None),  # (a picture of a kind Discord does not show)
        (b"MZ" + bytes(60), None),  # (a program)
        (b"", None),
        (b"BM" + bytes(40), None),  # (starts like a BMP, but is none: no header of a known size follows)
        (b"BM" + bytes(4) + b"\x01\x00\x00\x00" + bytes(4) + (40).to_bytes(4, "little"), None),  # (reserved fields not zero)
        (b"BM" + bytes(10), None),  # (too short to be one)
    ],
)
def test_the_first_bytes_tell_what_a_file_is(data: bytes, expected: str | None) -> None:
    assert detect_media_type(data) == expected


# ------------------------------------------------------------------ judging the start of a file


@pytest.mark.parametrize("data", [PNG, JPEG, GIF, WEBP, BMP, b"\x00\x00\x00\x1cftypavif" + bytes(40)])
def test_a_picture_is_taken_whatever_its_name_says(data: bytes) -> None:
    assert judge(MediaHead(data, 1_000, "image/whatever"), allow_video=False).startswith("image/")


@pytest.mark.parametrize(
    "content_type", [None, "", "application/octet-stream", "binary/octet-stream", "IMAGE/PNG; charset=x"]
)
def test_what_a_server_claims_that_says_nothing_or_is_right_does_not_matter(content_type: str | None) -> None:
    assert judge(MediaHead(PNG, None, content_type), allow_video=False) == "image/png"


def test_an_empty_file_is_refused() -> None:
    assert judge_error(MediaHead(b""), False).key == "empty"


@pytest.mark.parametrize(("allow_video", "key"), [(False, "not_image"), (True, "not_media")])
def test_what_is_no_picture_is_refused_by_its_bytes_not_its_name(allow_video: bool, key: str) -> None:
    assert judge_error(MediaHead(DOCUMENT, 64, "image/png"), allow_video).key == key


def test_a_video_is_refused_where_only_images_are_taken() -> None:
    assert judge_error(MediaHead(MP4, 1_000, "video/mp4"), False).key == "video_not_allowed"
    assert judge(MediaHead(MP4, 1_000, "video/mp4"), allow_video=True) == "video/mp4"
    assert judge(MediaHead(WEBM, 1_000), allow_video=True) == "video/webm"


@pytest.mark.parametrize(
    ("data", "claimed", "allow_video", "key"),
    [
        (PNG, "text/html", False, "not_image"),
        (PNG, "video/mp4", True, "not_media"),
        (MP4, "image/png", True, "not_media"),
        (PNG, "application/pdf", False, "not_image"),
    ],
)
def test_a_file_that_is_not_what_the_server_claims_is_refused(
    data: bytes, claimed: str, allow_video: bool, key: str
) -> None:
    assert judge_error(MediaHead(data, 1_000, claimed), allow_video).key == key


def test_the_size_is_held_against_the_limit_of_the_kind_of_file() -> None:
    assert judge(MediaHead(PNG, IMAGE_MAX_BYTES), allow_video=False) == "image/png"  # (exactly the limit is fine)
    too_large = judge_error(MediaHead(PNG, IMAGE_MAX_BYTES + 1), False)
    assert (too_large.key, too_large.variables) == ("too_large", {"limit": IMAGE_MAX_BYTES // MEGABYTE})

    assert judge(MediaHead(MP4, IMAGE_MAX_BYTES + 1), allow_video=True) == "video/mp4"  # (a video may be larger)
    assert judge_error(MediaHead(MP4, VIDEO_MAX_BYTES + 1), True).variables == {"limit": VIDEO_MAX_BYTES // MEGABYTE}


def judge_error(head: MediaHead, allow_video: bool) -> MediaCheckError:
    return _error(lambda: judge(head, allow_video=allow_video))


# ------------------------------------------------------------------ the texts


def _error_texts(language: SupportedLanguage) -> dict[str, str]:
    builder: Any = CATALOG[language]["builder"]
    texts: dict[str, str] = builder["media_check"]["errors"]
    return texts


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_problem_is_told_in_every_language(language: SupportedLanguage) -> None:
    assert set(_error_texts(language)) == set(_error_texts(GERMAN))

    for key in _error_texts(language):
        text = MediaCheckError(key, status=404, limit=10, max=2, problems="> x").located("Banner").text(language)
        assert text.startswith("› `❌` - **") and "Banner: " in text and "{" not in text


def test_the_place_of_a_problem_is_told_only_if_there_is_one() -> None:
    assert "Banner" not in MediaCheckError("empty").text(LANGUAGE)
    assert MediaCheckError("empty").located("").where == ""
    assert MediaCheckError("empty").located("#2").where == "#2: "


def test_every_problem_the_check_can_raise_has_a_text() -> None:
    raised = set(re.findall(r'MediaCheckError\(\s*"(\w+)"', inspect.getsource(media_check)))
    raised |= set(media_check._ERROR_KEYS_BY_STATUS.values()) | {"not_image", "not_media", "http_error"}

    assert raised <= set(_error_texts(GERMAN))


# ------------------------------------------------------------------ what can be seen without a request


def test_nothing_given_is_nothing_to_check() -> None:
    pick = screen_media([], "  \n \n")

    assert pick.empty and pick.count == 0


def test_an_upload_or_links_are_taken_one_link_to_a_line() -> None:
    upload = an_upload()
    assert screen_media([upload], "").uploads == (upload,)

    pick = screen_media([], f" {LINK} \n\nhttps://example.com/b.png\n", limit=2, slot="Gallery")
    assert pick.links == (LINK, "https://example.com/b.png") and pick.count == 2 and pick.slot == "Gallery"


def test_an_upload_and_a_link_together_are_refused() -> None:
    refusal = _refusal(uploads=(an_upload(),), links=LINK, slot="Banner")

    assert (refusal.key, refusal.where) == ("both", "Banner: ")


def test_more_than_a_slot_takes_are_refused() -> None:
    assert _refusal(uploads=(an_upload(), an_upload()), limit=1).variables == {"max": 1}
    assert _refusal(links=f"{LINK}\n{LINK}\n{LINK}", limit=2).key == "too_many"


@pytest.mark.parametrize(
    ("link", "key"),
    [
        ("not a link", "invalid_url"),
        ("ftp://example.com/a.png", "invalid_url"),
        ("https://nodot/a.png", "invalid_url"),
        ("https://example.com/" + "a" * MAX_EMBED_URL, "invalid_url"),
        ("https://192.168.0.1/a.png", "url_not_allowed"),
        ("https://8.8.8.8/a.png", "url_not_allowed"),
        ("https://example.com:8443/a.png", "url_not_allowed"),
    ],
)
def test_a_link_that_may_not_be_requested_is_refused(link: str, key: str) -> None:
    assert _refusal(links=link).key == key


def test_the_place_of_a_refused_link_is_told_by_its_number() -> None:
    refusal = _refusal(links=f"{LINK}\nnot a link", limit=2, slot="Gallery")

    assert (refusal.key, refusal.where) == ("invalid_url", "Gallery #2: ")


@pytest.mark.parametrize(("allow_video", "key"), [(False, "not_image"), (True, "not_media")])
def test_an_upload_that_is_no_picture_is_refused_by_name_and_claimed_type(allow_video: bool, key: str) -> None:
    document = an_upload(filename="notes.txt", content_type="text/plain")

    assert _refusal(uploads=(document,), allow_video=allow_video).key == key


def test_a_video_upload_is_taken_where_videos_are_taken_only() -> None:
    clip = an_upload(filename="clip.mp4", content_type="video/mp4")

    assert screen_media([clip], "", allow_video=True).count == 1
    assert _refusal(uploads=(clip,)).key == "not_image"


def test_an_upload_that_is_too_large_is_refused_by_the_size_discord_names() -> None:
    assert screen_media([an_upload(size=IMAGE_MAX_BYTES)], "").count == 1
    assert _refusal(uploads=(an_upload(size=IMAGE_MAX_BYTES + 1),)).variables == {"limit": IMAGE_MAX_BYTES // MEGABYTE}

    clip = an_upload(filename="clip.mp4", content_type="video/mp4", size=VIDEO_MAX_BYTES + 1)
    assert _refusal(uploads=(clip,), allow_video=True).variables == {"limit": VIDEO_MAX_BYTES // MEGABYTE}


def test_the_place_of_a_refused_upload_is_told_by_its_number() -> None:
    uploads = (an_upload(), an_upload(filename="a.txt", content_type=None))

    assert _refusal(uploads=uploads, limit=2).where == "#2: "


# ------------------------------------------------------------------ looking at the files themselves


def _pick(*, uploads: tuple[MagicMock, ...] = (), links: tuple[str, ...] = (), allow_video: bool = False) -> MediaPick:
    return MediaPick(uploads, links, allow_video, "Slot")


async def test_nothing_is_requested_and_nothing_deferred_for_an_empty_pick(media_network: AsyncMock) -> None:
    interaction = make_interaction()

    assert await verify_media(interaction, MediaPick()) == []

    media_network.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()


async def test_the_addresses_of_the_checked_files_come_back_in_order(media_network: AsyncMock) -> None:
    interaction = make_interaction()
    uploads = (an_upload(url="https://cdn.example/a.png"), an_upload(url="https://cdn.example/b.png"))

    assert await verify_media(interaction, _pick(uploads=uploads)) == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
    ]
    assert await verify_media(interaction, _pick(links=(LINK, "https://example.com/c.png"))) == [
        LINK,
        "https://example.com/c.png",
    ]

    assert [call.args[0] for call in media_network.await_args_list] == [
        "https://cdn.example/a.png",
        "https://cdn.example/b.png",
        LINK,
        "https://example.com/c.png",
    ]
    interaction.response.defer.assert_awaited_once_with()  # (once: from then on the interaction is deferred)


async def test_an_upload_is_judged_by_the_size_discord_names_not_the_one_the_server_says(media_network: AsyncMock) -> None:
    media_network.side_effect = None
    media_network.return_value = MediaHead(PNG, 1_000, "image/png")

    refusal = await _verify_error(_pick(uploads=(an_upload(size=IMAGE_MAX_BYTES + 1),)))

    assert refusal.key == "too_large"


async def test_a_file_that_is_no_picture_is_refused_whatever_it_is_called(media_network: AsyncMock) -> None:
    media_network.side_effect = None
    media_network.return_value = MediaHead(DOCUMENT, 64, "image/png")

    assert (await _verify_error(_pick(uploads=(an_upload(),)))).key == "not_image"
    assert (await _verify_error(_pick(links=(LINK,), allow_video=True))).key == "not_media"


async def test_the_first_file_that_is_no_picture_is_the_one_that_is_told(media_network: AsyncMock) -> None:
    media_network.side_effect = lambda url: MediaHead(DOCUMENT if "bad" in url else PNG, 64, None)

    refusal = await _verify_error(_pick(links=(LINK, "https://example.com/bad1", "https://example.com/bad2")))

    assert (refusal.key, refusal.where) == ("not_image", "Slot #2: ")


async def test_a_picture_that_cannot_be_fetched_is_told_with_its_place(media_network: AsyncMock) -> None:
    media_network.side_effect = MediaCheckError("not_found", status=404)

    refusal = await _verify_error(_pick(links=(LINK,)))

    assert (refusal.key, refusal.where, refusal.variables) == ("not_found", "Slot: ", {"status": 404})


async def test_whatever_else_goes_wrong_ends_in_a_message_too(
    media_network: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    media_network.side_effect = RuntimeError("a bug")

    with caplog.at_level(logging.ERROR, logger="discord"):
        refusal = await _verify_error(_pick(links=(LINK,)))

    assert (refusal.key, refusal.where) == ("failed", "Slot: ")
    assert "failed unexpectedly" in caplog.text


async def test_an_interaction_that_is_deferred_already_is_not_deferred_again() -> None:
    interaction = make_interaction()
    await interaction.response.defer()

    await verify_media(interaction, _pick(links=(LINK,)))

    interaction.response.defer.assert_awaited_once_with()


async def _verify_error(pick: MediaPick) -> MediaCheckError:
    with pytest.raises(MediaCheckError) as raised:
        await verify_media(make_interaction(), pick)
    return raised.value


# ------------------------------------------------------------------ requesting the start of a file


class FakeResponse:
    """What `session.get(...)` is: it answers when entered, or fails."""

    def __init__(
        self,
        status: int = 200,
        headers: dict[str, str] | None = None,
        body: bytes = PNG,
        *,
        fails: BaseException | None = None,
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self._fails = fails
        reads: Any = AsyncMock(return_value=body[:HEAD_BYTES])
        if len(body) < HEAD_BYTES:  # (a file shorter than that is read up to its end)
            reads = AsyncMock(side_effect=asyncio.IncompleteReadError(body, HEAD_BYTES))
        self.content = SimpleNamespace(readexactly=reads)

    async def __aenter__(self) -> FakeResponse:
        if self._fails is not None:
            raise self._fails
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


class FakeSession:
    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = list(responses)
        self.requested: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.requested.append((url, kwargs))
        return self.responses.pop(0)


async def _head_of(*responses: FakeResponse, url: str = LINK) -> tuple[MediaHead, FakeSession]:
    session = FakeSession(*responses)
    return await read_head(session, url), session  # type: ignore[arg-type]


async def _failure_of(*responses: FakeResponse, url: str = LINK) -> MediaCheckError:
    with pytest.raises(MediaCheckError) as raised:
        await read_head(FakeSession(*responses), url)  # type: ignore[arg-type]
    return raised.value


async def test_only_the_start_of_the_file_is_asked_for_and_read_without_following_anything() -> None:
    response = FakeResponse(206, {"Content-Range": "bytes 0-4095/123456", "Content-Type": "image/png"}, PNG * 200)

    head, session = await _head_of(response)

    assert head == MediaHead((PNG * 200)[:HEAD_BYTES], 123456, "image/png")
    ((url, options),) = session.requested
    assert url == LINK and options["allow_redirects"] is False
    assert options["headers"]["Range"] == f"bytes=0-{HEAD_BYTES - 1}"
    assert options["headers"]["Accept-Encoding"] == "identity" and "Mozilla/5.0" in options["headers"]["User-Agent"]
    response.content.readexactly.assert_awaited_once_with(HEAD_BYTES)


@pytest.mark.parametrize(
    ("status", "headers", "size"),
    [
        (200, {"Content-Length": "5000"}, 5000),
        (200, {}, None),  # (a server that does not say)
        (200, {"Content-Length": "chunked?"}, None),
        (206, {"Content-Range": "bytes 0-9/*"}, None),
        (206, {}, None),
    ],
)
async def test_the_size_of_the_file_is_taken_from_what_the_server_says(
    status: int, headers: dict[str, str], size: int | None
) -> None:
    head, _ = await _head_of(FakeResponse(status, headers, PNG * 200))

    assert head.size == size


async def test_a_file_shorter_than_the_start_is_read_up_to_its_end() -> None:
    head, _ = await _head_of(FakeResponse(200, {"Content-Length": str(len(PNG))}, PNG))

    assert head == MediaHead(PNG, len(PNG), None)


async def test_redirects_are_followed_a_few_times_and_checked_every_time() -> None:
    first = FakeResponse(301, {"Location": "/moved"}, b"")
    second = FakeResponse(302, {"Location": "https://other.example/final.png"}, b"")

    head, session = await _head_of(first, second, FakeResponse(), url="https://example.com/start")

    assert [url for url, _ in session.requested] == [
        "https://example.com/start",
        "https://example.com/moved",
        "https://other.example/final.png",
    ]
    assert head.data == PNG


@pytest.mark.parametrize(
    ("responses", "key"),
    [
        ([FakeResponse(301, {"Location": "http://127.0.0.1/admin"})], "url_not_allowed"),  # (into the own network)
        ([FakeResponse(301, {"Location": "ftp://example.com/a.png"})], "url_not_allowed"),
        ([FakeResponse(301, {"Location": "/again"})] * (MAX_REDIRECTS + 1), "redirects"),
        ([FakeResponse(301, {})], "http_error"),  # (a redirect that leads nowhere)
    ],
)
async def test_a_redirect_that_must_not_be_followed_or_leads_nowhere_is_refused(
    responses: list[FakeResponse], key: str
) -> None:
    assert (await _failure_of(*responses)).key == key


async def test_a_link_that_may_not_be_requested_is_not_requested() -> None:
    session = FakeSession()

    with pytest.raises(MediaCheckError) as raised:
        await read_head(session, "https://192.168.0.1/a.png")  # type: ignore[arg-type]

    assert raised.value.key == "url_not_allowed" and session.requested == []


@pytest.mark.parametrize(
    ("status", "key"),
    [
        (404, "not_found"),
        (410, "not_found"),
        (401, "forbidden"),
        (403, "forbidden"),
        (416, "empty"),  # (a range of a file with nothing in it)
        (429, "http_error"),
        (500, "http_error"),
        (204, "http_error"),
    ],
)
async def test_an_answer_that_brings_no_file_is_told_by_its_status(status: int, key: str) -> None:
    failure = await _failure_of(FakeResponse(status, {}, b""))

    assert (failure.key, failure.variables["status"]) == (key, status)


def _bare(error_class: type[BaseException]) -> BaseException:
    """An error of `error_class` made without its constructor (aiohttp's want a connection key and the like)."""
    return error_class.__new__(error_class)


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (TimeoutError(), "timeout"),
        (aiohttp.ServerTimeoutError("slow"), "timeout"),
        (_bare(aiohttp.ClientSSLError), "ssl_error"),
        (aiohttp.ClientPayloadError("cut off"), "broken"),
        (aiohttp.InvalidURL("odd"), "invalid_url"),
        (_bare(aiohttp.ClientConnectorError), "unreachable"),  # (also what an address of the own network ends in)
        (aiohttp.ClientError("any"), "unreachable"),
        (OSError("no public address"), "unreachable"),
        (ValueError("odd address"), "invalid_url"),
        (UnicodeError("odd name"), "invalid_url"),
    ],
)
async def test_what_goes_wrong_while_a_link_is_requested_is_told(error: BaseException, key: str) -> None:
    assert (await _failure_of(FakeResponse(fails=error))).key == key


async def test_a_file_that_breaks_off_while_it_is_read_is_told() -> None:
    response = FakeResponse()
    response.content.readexactly.side_effect = aiohttp.ClientPayloadError("cut off")

    assert (await _failure_of(response)).key == "broken"


# ------------------------------------------------------------------ the session that requests it


async def test_the_start_of_a_file_is_requested_in_a_session_that_only_reaches_public_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[aiohttp.ClientSession, object, bool]] = []

    async def request(client: aiohttp.ClientSession, url: str) -> MediaHead:
        connector = client.connector
        assert connector is not None and url == LINK
        seen.append((client, connector._resolver, client.trust_env))  # type: ignore[attr-defined]
        return MediaHead(PNG)

    monkeypatch.setattr(media_check, "read_head", request)

    assert await fetch_head(LINK) == MediaHead(PNG)

    ((session, resolver, trust_env),) = seen
    assert isinstance(resolver, SafeResolver) and not trust_env  # (only public addresses; no proxy from the environment)
    assert session.closed  # (and closed again afterwards)


async def test_all_the_redirects_together_may_not_take_longer_than_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(_session: aiohttp.ClientSession, _url: str) -> MediaHead:
        await asyncio.sleep(1)
        return MediaHead(PNG)

    monkeypatch.setattr(media_check, "read_head", slow)
    monkeypatch.setattr(media_check, "CHECK_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(MediaCheckError) as raised:
        await fetch_head(LINK)

    assert raised.value.key == "timeout"


# ------------------------------------------------------------------ what Discord refuses


def test_a_message_discord_refuses_because_of_a_link_is_explained() -> None:
    text = rejected_text(LANGUAGE, discord_refusal())

    assert text == MediaCheckError("rejected", problems="> Link: Not a well formed URL.").text(LANGUAGE)


def test_a_refusal_with_no_reason_says_so() -> None:
    text = rejected_text(LANGUAGE, discord_refusal(text="Invalid Form Body"))

    assert text is not None and "> " in text


@pytest.mark.parametrize(
    "error",
    [
        discord_refusal(status=500, code=0, text="Internal Server Error"),
        discord_refusal(code=10003),
        discord_refusal(status=403),
    ],
)
def test_an_error_of_discord_that_is_no_refusal_is_not_explained(error: HTTPException) -> None:
    assert rejected_text(LANGUAGE, error) is None


# ------------------------------------------------------------------ the fields of a modal


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_field_for_a_link_takes_one_link_and_the_one_for_several_a_line_each(language: SupportedLanguage) -> None:
    single = link_field(language, "Label")
    several = link_field(language, "Label", several=True)

    assert (single.style, single.max_length, single.required) == (TextStyle.short, MAX_EMBED_URL, False)
    assert (several.style, several.max_length, several.required) == (TextStyle.paragraph, MAX_LINKS_LENGTH, False)
    assert single.placeholder and several.placeholder and single.placeholder != several.placeholder
    assert upload_hint(language) and len(upload_hint(language)) <= 100  # (the most a note below a field may be)


def test_the_limits_are_those_of_a_picture_of_discord() -> None:
    assert 0 < IMAGE_MAX_BYTES <= VIDEO_MAX_BYTES and HEAD_BYTES >= 256  # (enough for the `ftyp` box of an AVIF)
