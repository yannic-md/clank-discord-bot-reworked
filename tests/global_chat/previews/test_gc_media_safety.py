import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord import HTTPException, NotFound

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import EMBED_GALLERY_MAX, MEDIA_MAX_FILES
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.previews import media as media_module
from features.global_chat.previews.media import MediaCollector, declared_family, detect_type
from features.global_chat.safety.guards import Verdict
from features.global_chat.safety.link_safety import LinkSafety, host_of, hosts_in, links_in, path_of, registered_domain
from tests.global_chat.message_support import make_message
from tests.global_chat.runtime_support import connect, make_runtime

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
JPG = b"\xff\xd8\xff\xe0" + b"x" * 20
GIF = b"GIF89a" + b"x" * 20
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 "
WEBM = b"\x1a\x45\xdf\xa3" + b"x" * 20
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"x" * 20
MOV = b"\x00\x00\x00\x14ftypqt  " + b"x" * 20
AVIF = b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1miaf" + b"x" * 20
AVIS = b"\x00\x00\x00\x18ftypavis\x00\x00\x00\x00avismsf1" + b"x" * 20
AVIF_AMONG_OTHERS = b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00miafavif" + b"x" * 20  # (the encoder named another one first)
MP4_WITH_AV1 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomav01" + b"x" * 20  # a video that only has AV1 inside
EXE = b"MZ\x90\x00" + b"x" * 20


#
#                                       MEDIA
#


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (PNG, "image/png"),
        (JPG, "image/jpeg"),
        (GIF, "image/gif"),
        (WEBP, "image/webp"),
        (WEBM, "video/webm"),
        (MP4, "video/mp4"),
        (MOV, "video/quicktime"),
        (AVIF, "image/avif"),
        (AVIS, "image/avif"),
        (AVIF_AMONG_OTHERS, "image/avif"),
        (MP4_WITH_AV1, "video/mp4"),
        (b"\x00\x00\x00\x08ftyp", "video/mp4"),  # (a box with no brands at all)
        (EXE, None),
        (b"", None),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", None),
    ],
)
def test_the_type_of_a_file_is_told_by_its_first_bytes(data: bytes, expected: str | None) -> None:
    assert detect_type(data) == expected


@pytest.mark.parametrize(
    ("content_type", "filename", "expected"),
    [
        ("image/png", "x.bin", "image"),
        ("video/mp4; codecs=avc1", "x", "video"),
        (None, "clip.mp4", "video"),
        (None, "photo.jpeg", "image"),
        ("application/zip", "x.png", "application"),
        (None, "no-extension", None),
        ("", "", None),
    ],
)
def test_what_the_sender_claims_a_file_is(content_type: str | None, filename: str, expected: str | None) -> None:
    assert declared_family(content_type, filename) == expected


@pytest.mark.parametrize("language", [SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH])
def test_the_hint_for_a_file_type_that_is_not_allowed_names_no_file_endings(language: SupportedLanguage) -> None:
    text = translate(language, "global_chat.hint.media_type", mention="<@5>")

    assert "<@5>" in text
    assert not any(ending in text.upper() for ending in ("PNG", "JPG", "GIF", "WEBP", "AVIF", "MP4", "MOV", "WEBM"))


def _attachment(
    data: bytes = PNG,
    *,
    filename: str = "photo.png",
    content_type: str | None = "image/png",
    size: int | None = None,
    spoiler: bool = False,
    description: str | None = None,
) -> Any:
    return SimpleNamespace(
        filename=filename,
        content_type=content_type,
        size=len(data) if size is None else size,
        url=f"https://cdn/{filename}",
        description=description,
        is_spoiler=lambda: spoiler,
        read=AsyncMock(return_value=data),
    )


async def _collect(collector: MediaCollector, *attachments: Any) -> Draft:
    draft = Draft("")
    await collector.step(make_message(attachments=list(attachments)), connect(make_runtime()), draft)
    return draft


async def test_a_message_without_attachments_is_left_alone() -> None:
    draft = await _collect(MediaCollector())

    assert (draft.files, draft.attachments, draft.rejection) == ([], [], None)


async def test_images_and_videos_are_downloaded_once_and_named_safely() -> None:
    first = _attachment(PNG, filename="my holiday ünïcode.png", description="a beach")
    second = _attachment(MP4, filename="clip.MP4", content_type="video/mp4", spoiler=True)
    third = _attachment(AVIF, filename="photo.avif", content_type="image/avif")

    draft = await _collect(MediaCollector(), first, second, third)

    assert draft.rejection is None
    assert [(file.filename, file.data, file.description) for file in draft.files] == [
        ("media-1.png", PNG, "a beach"),
        ("SPOILER_media-2.mp4", MP4, None),
        ("media-3.avif", AVIF, None),
    ]
    assert draft.attachments[0] == {
        "kind": "file",
        "filename": "media-1.png",
        "url": "https://cdn/my holiday ünïcode.png",
        "content_type": "image/png",
        "size": len(PNG),
    }
    first.read.assert_awaited_once()


async def test_as_many_files_as_an_embed_can_show_are_taken() -> None:
    attachments = [_attachment(PNG, filename=f"{number}.png") for number in range(MEDIA_MAX_FILES)]

    draft = await _collect(MediaCollector(), *attachments)

    assert draft.rejection is None
    assert [file.filename for file in draft.files] == [f"media-{number}.png" for number in range(1, MEDIA_MAX_FILES + 1)]
    assert MEDIA_MAX_FILES == EMBED_GALLERY_MAX == 4


@pytest.mark.parametrize(
    ("attachments", "hint", "variables"),
    [
        ([_attachment(PNG, filename="a.png") for _ in range(5)], "media_count", {"limit": 4}),  # (what one embed can show)
        ([_attachment(b"PK\x03\x04zip", filename="a.zip", content_type="application/zip")], "media_type", {}),
        ([_attachment(PNG, size=9 * 1024 * 1024)], "media_size", {"limit": 8}),
        ([_attachment(PNG, size=7 * 1024 * 1024) for _ in range(3)], "media_size", {"limit": 20}),
    ],
)
async def test_what_is_not_allowed_is_turned_down_before_anything_is_downloaded(
    attachments: list[Any], hint: str, variables: dict[str, int]
) -> None:
    draft = await _collect(MediaCollector(), *attachments)

    assert draft.rejection == Verdict(hint, variables)
    assert draft.files == []
    assert all(attachment.read.await_count == 0 for attachment in attachments)


@pytest.mark.parametrize(
    ("data", "content_type", "filename", "hint"),
    [
        (EXE, "image/png", "virus.png", "media_type"),  # a program renamed to .png
        (PNG, "video/mp4", "fake.mp4", "media_type"),  # an image that claims to be a video
        (PNG + b"x" * (2 * 1024 * 1024), "image/png", "big.png", "media_size"),  # larger than it said it was
    ],
)
async def test_a_file_that_is_not_what_it_says_or_larger_than_it_said_is_turned_down(
    data: bytes, content_type: str, filename: str, hint: str
) -> None:
    attachment = _attachment(data, filename=filename, content_type=content_type, size=1000)
    collector = MediaCollector(max_bytes=1024 * 1024)

    draft = await _collect(collector, attachment)

    assert draft.rejection is not None
    assert draft.rejection.hint_key == hint
    assert draft.files == []


@pytest.mark.parametrize("error", [NotFound, HTTPException, TimeoutError])
async def test_files_that_cannot_be_loaded_turn_the_message_down(error: type[Exception]) -> None:
    attachment = _attachment()
    attachment.read.side_effect = (
        error(SimpleNamespace(status=404, reason="x"), "gone") if issubclass(error, HTTPException) else error()
    )

    draft = await _collect(MediaCollector(), attachment)

    assert draft.rejection == Verdict("media_failed", {})


async def test_a_download_that_takes_too_long_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(_self: Any) -> bytes:
        import asyncio

        await asyncio.sleep(10)
        return PNG

    monkeypatch.setattr(media_module.MediaCollector, "_download", staticmethod(never))

    draft = await _collect(MediaCollector(timeout=0.01), _attachment())

    assert draft.rejection == Verdict("media_failed", {})


#
#                                       LINK SAFETY
#


@pytest.mark.parametrize(
    ("link", "host"),
    [
        ("https://WWW.Example.COM/path?x=1", "example.com"),
        ("http://user:pass@evil.example.org:8080/x", "evil.example.org"),
        ("example.com/page", "example.com"),
        ("https://example.com./x", "example.com"),
        ("https://[::1]/x", "::1"),
    ],
)
def test_the_host_of_a_link_is_found_whatever_it_is_dressed_in(link: str, host: str) -> None:
    assert host_of(link) == host


@pytest.mark.parametrize("link", ["", "https:///path", "http://[broken", "   "])
def test_a_link_without_a_host_has_none(link: str) -> None:
    assert host_of(link) is None


@pytest.mark.parametrize(
    ("host", "registered"),
    [
        ("login.example.com", "example.com"),
        ("example.com", "example.com"),
        ("shop.example.co.uk", "example.co.uk"),
        ("a.b.c.example.org", "example.org"),
        ("localhost", "localhost"),
    ],
)
def test_the_registered_domain_of_a_host(host: str, registered: str) -> None:
    assert registered_domain(host) == registered


def test_all_the_links_and_bare_addresses_of_a_text_are_found_once() -> None:
    text = (
        "see https://Example.com/a, (https://example.com/b) and www.other.org! also grabify.link/xyz or bit.ly "
        "mail me at joe@mailer.com, version 1.2.3 or file.txt, https://example.com/a and bit.ly. Also goo.gl, ok"
    )

    assert hosts_in(text) == ["example.com", "other.org", "grabify.link", "bit.ly", "file.txt", "goo.gl"]


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("grabify.link", "blocklist"),
        ("sub.iplogger.org", "blocklist"),
        ("instagram.com", "social"),
        ("l.instagram.com", "social"),
        ("instagr.am", "social"),
        ("ig.me", "social"),
        ("doxbin.org", "doxxing"),
        ("www.doxbin.com", "doxxing"),
        ("doxbin.xyz", "doxxing"),  # (the site changes its ending: it is the name that counts)
        ("maps.app.goo.gl", "location"),
        ("maps.google.com", "location"),
        ("maps.google.de", "location"),
        ("earth.google.com", "location"),
        ("google.com", None),
        ("mail.google.com", None),
        ("instagrammer.example", None),
        ("1.2.3.4", "ip_address"),
        ("[::1]", "ip_address"),
        ("localhost", "ip_address"),
        ("intranet", "ip_address"),
        ("bit.ly", "shortener"),
        ("xn--dscord-gva.com", "punycode"),
        ("dlscord.com", "lookalike"),  # an l for the i
        ("d1scord.com", "lookalike"),  # a 1 for the i
        ("discord.xyz", "lookalike"),  # the right name on the wrong domain
        ("discord.com.evil.example", "lookalike"),  # the real address first, somebody else's behind it
        ("www.discord.com.evil.example", "lookalike"),
        ("login.discordapp.com.evil.example", "lookalike"),
        ("steamcommunity.com.evil.example", "lookalike"),
        ("discord.com-login.xyz", "lookalike"),
        ("discord.com.au", "lookalike"),
        ("discord.gg.evil.example", "lookalike"),
        ("evil.example", None),
        ("notdiscord.com", None),  # (it is not the address that is written first)
        ("support.discord.com", None),
        ("discord-nitro.com", "lookalike"),
        ("free-steam-gift.com", None),  # no name of Steam in a way that imitates it
        ("steamcommunnity.com", "lookalike"),
        ("discord.com", None),
        ("cdn.discordapp.com", None),
        ("discord.gg", None),
        ("discordbotlist.com", None),
        ("example.com", None),
        ("github.com", None),
    ],
)
def test_what_is_wrong_with_an_address(host: str, reason: str | None) -> None:
    assert LinkSafety().reason_for(host) == reason


@pytest.mark.parametrize(
    ("reason", "hosts"),
    [
        (
            "social",
            [
                "facebook.com",
                "m.facebook.com",
                "fb.me",
                "fb.watch",
                "m.me",
                "snapchat.com",
                "linkedin.com",
                "de.linkedin.com",
            ],
        ),
        (
            "location",
            [
                "maps.apple.com",
                "www.openstreetmap.org",
                "osm.org",
                "waze.com",
                "what3words.com",
                "w3w.co",
                "life360.com",
                "wego.here.com",
            ],
        ),
        ("messenger", ["t.me", "telegram.org", "telegram.me", "wa.me", "chat.whatsapp.com", "web.whatsapp.com"]),
        ("payment", ["paypal.me", "cash.app", "venmo.com", "revolut.me"]),
        (
            "filehost",
            [
                "mega.nz",
                "mega.io",
                "mediafire.com",
                "download.mediafire.com",
                "gofile.io",
                "wetransfer.com",
                "we.tl",
                "files.catbox.moe",
            ],
        ),
        ("paste", ["pastebin.com", "www.pastebin.pl", "pastebin.example"]),
        ("gambling", ["stake.com", "stake.us", "www.stake.bet"]),
        (
            "adult",
            [
                "pornhub.com",
                "de.pornhub.com",
                "xvideos.com",
                "xnxx.com",
                "xhamster.desi",
                "onlyfans.com",
                "fansly.com",
                "e621.net",
                "rule34.xxx",
                "something.xxx",
                "site.porn",
                "site.sex",
                "site.adult",
            ],
        ),
    ],
)
def test_the_sites_of_the_restricted_groups_are_kept_out_with_the_reason_of_their_group(
    reason: str, hosts: list[str]
) -> None:
    safety = LinkSafety()

    assert [safety.reason_for(host) for host in hosts] == [reason] * len(hosts)
    assert translate(SupportedLanguage.GERMAN, f"global_chat.link.reason.{reason}")
    assert translate(SupportedLanguage.ENGLISH, f"global_chat.link.reason.{reason}")


@pytest.mark.parametrize(
    "host",
    [
        "apple.com",
        "music.apple.com",
        "bing.com",
        "paypal.com",
        "stakeholder.com",
        "mega.example",
        "telegram.example",
        "facebook.example",
        "drive.google.com",
        "dropbox.com",
        "github.com",
        "gist.github.com",
        "openstreetmap.example",
        "pornography.example",
    ],
)
def test_what_only_looks_a_little_like_a_restricted_site_is_let_through(host: str) -> None:
    assert LinkSafety().reason_for(host) is None


@pytest.mark.parametrize(
    ("link", "reason"),
    [
        ("https://www.bing.com/maps?cp=52~13", "location"),
        ("https://yandex.com/maps/213/moscow/", "location"),
        ("https://www.paypal.com/paypalme/someone", "payment"),
        ("https://www.paypal.com/de/home", None),
        ("https://www.bing.com/search?q=maps", None),
    ],
)
def test_sites_that_are_only_partly_restricted_are_found_by_the_path_of_the_link(link: str, reason: str | None) -> None:
    problem = LinkSafety().first_problem(link)

    assert (problem[1] if problem else None) == reason


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("http://[::1]/admin", ("::1", "ip_address")),
        ("see https://[2001:db8::1]:8080/x now", ("2001:db8::1", "ip_address")),
        ("HTTP://[FE80::1]/", ("fe80::1", "ip_address")),
        ("https://discord.com@evil.example/login", ("evil.example", "lookalike")),
        ("https://discord.gg:x@evil.example", ("evil.example", "lookalike")),
        ("https://www.steamcommunity.com@evil.example/gift", ("evil.example", "lookalike")),
        ("https://user:pass@example.com/", None),  # (a user name is no reason)
        ("https://example.com/discord.com/login", None),  # (what is after the host is open to see)
        ("https://[not-an-address", None),
        ("https://?nothing", None),  # (a link without a host)
    ],
)
def test_the_tricks_with_the_address_of_a_link_are_found(text: str, problem: tuple[str, str] | None) -> None:
    assert LinkSafety().first_problem(text) == problem


def test_a_link_that_cannot_be_read_has_no_user_name_to_look_at() -> None:
    assert LinkSafety._official_as_user("http://[broken") is False
    assert LinkSafety._official_as_user("https://discord.com@evil.example") is True
    assert LinkSafety._official_as_user("evil.example/discord.com") is False


def test_the_links_of_a_text_are_found_with_their_path_in_order() -> None:
    text = "a instagram.com/someone, b (https://www.google.com/maps/place/Berlin) c grabify.link/xyz? d www.other.org/x/y."

    assert links_in(text) == [
        "instagram.com/someone",
        "https://www.google.com/maps/place/Berlin",
        "grabify.link/xyz",
        "www.other.org/x/y",
    ]
    assert links_in("no links, just words") == []
    assert [path_of(link) for link in links_in(text)] == ["/someone", "/maps/place/Berlin", "/xyz", "/x/y"]
    assert path_of("example.com") == "" and path_of("http://[bad") == ""


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("see https://www.google.com/maps/place/Berlin", ("google.com", "location")),
        ("google.de/maps?q=home", ("google.de", "location")),
        ("https://www.google.co.uk/MAPS/dir/a/b", ("google.co.uk", "location")),
        ("https://maps.google.com/?q=52.5,13.4", ("maps.google.com", "location")),
        ("https://maps.app.goo.gl/AbC123", ("maps.app.goo.gl", "location")),
        ("https://www.instagram.com/p/abc", ("instagram.com", "social")),
        ("instagram.com/someone and more", ("instagram.com", "social")),
        ("https://doxbin.org/upload/someone", ("doxbin.org", "doxxing")),
        ("https://www.google.com/search?q=maps", None),  # (a search is no map)
        ("https://www.google.com/", None),
        ("https://www.google.com/mapsfoo", ("google.com", "location")),  # (any path that starts like it)
        ("https://docs.google.com/document/d/1", None),
        ("https://maps.example.com/", None),
        ("https://example.com/maps/europe", None),
    ],
)
def test_sites_that_do_not_belong_in_the_chat_are_found_by_their_host_or_their_path(
    text: str, problem: tuple[str, str] | None
) -> None:
    assert LinkSafety().first_problem(text) == problem


async def test_a_message_with_a_restricted_link_is_turned_down_with_the_reason_in_its_words() -> None:
    safety = LinkSafety()

    verdict = await safety.check_text("my place: https://www.google.com/maps/place/Home", 5)

    assert verdict == Verdict("link_blocked", {"reason": "location"})
    assert translate(SupportedLanguage.GERMAN, "global_chat.link.reason.location").startswith("Links auf Karten")
    assert translate(SupportedLanguage.ENGLISH, "global_chat.link.reason.doxxing").startswith("the site is used")
    assert translate(SupportedLanguage.GERMAN, "global_chat.link.reason.social").startswith("Links auf dieses soziale")


def test_the_list_of_harmful_sites_can_grow_and_shrink() -> None:
    safety = LinkSafety()

    safety.block("WWW.Evil.Example")
    assert safety.reason_for("evil.example") == "blocklist"
    safety.unblock("www.evil.example")
    safety.unblock("never.blocked")
    assert safety.reason_for("evil.example") is None
    safety.unblock("grabify.link")
    assert safety.reason_for("grabify.link") is None


def test_the_first_harmful_link_of_a_text_is_the_problem() -> None:
    safety = LinkSafety()

    assert safety.first_problem("hello https://example.com and https://bit.ly/x and grabify.link") == ("bit.ly", "shortener")
    assert safety.first_problem("hello https://example.com") is None
    assert safety.first_problem("no links") is None


async def test_a_text_with_a_harmful_link_does_not_pass_a_check_and_a_good_one_does() -> None:
    safety = LinkSafety()

    assert await safety.check_text("https://bit.ly/x", 5) == Verdict("link_blocked", {"reason": "shortener"})
    assert await safety.check_text("https://example.com", 5) is None


async def test_the_guard_stops_a_message_says_why_in_the_server_language_and_tells_the_team(
    caplog: pytest.LogCaptureFixture,
) -> None:
    safety = LinkSafety()
    config = connect(make_runtime(), language=SupportedLanguage.GERMAN)
    told: list[tuple[int, int, str, str]] = []

    def broken(*_: Any) -> None:
        raise RuntimeError("a bug")

    safety.on_blocked.extend([lambda *arguments: told.append(arguments), broken])

    with caplog.at_level(logging.ERROR, logger="discord"):
        verdict = await safety.guard(make_message(content="look: grabify.link/abc"), config)

    assert verdict == Verdict(
        "link_blocked", {"reason": translate(SupportedLanguage.GERMAN, "global_chat.link.reason.blocklist")}
    )
    assert told == [(5, 1, "grabify.link", "blocklist")]
    assert "listener of the link protection failed" in caplog.text
    assert await safety.guard(make_message(content="nothing to see"), config) is None
