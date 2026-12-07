# ruff: noqa: E501
from typing import Any
from unittest.mock import MagicMock

import pytest
from discord import Guild

from core.discord_api import emoji as emoji_tables
from core.discord_api.emoji import is_discord_emoji
from features.misc.builder.validation import convert_to_emoji, is_valid_url

# ------------------------------------------------------------------ emoji

ACCEPTED_EMOJI = [
    "😀", "❤️", "❤", "👍🏽", "👨‍👩‍👧", "🏳️‍🌈", "🇩🇪", "🇩", "1️⃣", "#️⃣", "*️⃣", "0⃣", "▶️", "▶", "⭐", "✔", "✔️", "☺", "☺️", "🧑‍💻", "ℹ️", "ℹ", "♥",
    "‼️", "🫠", "🫨", "🪿", "🧌", "🛜", "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "👩🏿‍🤝‍👨🏼", "♀", "♂️", "↩️", "〰️", "㊗️", "©", "®", "™", "🕶️", "🕳️", "☝🏽", "🏴‍☠️", "❤️‍🔥", "🧑🏽‍🤝‍🧑🏻",
    "🔥", "🎮", "📚", "✅", "❌", "⌚", "🙂", "😃", "🧩", "🎯",
]  # fmt: skip
REFUSED_EMOJI = [
    "©️", "®️", "™️", "★", "→", "€", "中", "😀😀", "​", "🙂​", "𝓐", "†", "℃", "‿", "ä", "abc", "a", "1", "#", "*", ":smile:", "smile", "⌚️", "⭐️",
    "✅️", "🔥️", "", " ", "🙂🙂🙂", "😀🏽", "❤🏻", "🇩🇪🇺🇸", "🏴󠁧󠁢󠁥󠁮󠁧", "🧑‍", "‍", "️", "⃣", "🙂️", "x" * 20, "😀" * 17,
]  # fmt: skip


UNICODE_17_EMOJI = [0x1F6D8, 0x1FA8A, 0x1FA8E, 0x1FAC8, 0x1FACD, 0x1FAEA, 0x1FAEF]
"""The emoji Unicode 17 added: Discord takes them although the Unicode data of Python 3.14 does not know them yet."""


@pytest.mark.parametrize("code", UNICODE_17_EMOJI)
def test_the_emoji_of_unicode_17_are_taken(code: int) -> None:
    assert is_discord_emoji(chr(code)), hex(code)


@pytest.mark.parametrize("code", [0x1F6D9, 0x1F6DB, 0x1FA8B, 0x1FA8D, 0x1FAC7, 0x1FACC, 0x1FAEB, 0x1FAEE])
def test_the_code_points_next_to_the_newest_emoji_are_still_refused(code: int) -> None:
    assert not is_discord_emoji(chr(code)), hex(code)


@pytest.mark.parametrize("text", ACCEPTED_EMOJI)
def test_discord_takes_these_emoji(text: str) -> None:
    assert is_discord_emoji(text), text.encode("unicode_escape")


@pytest.mark.parametrize("text", REFUSED_EMOJI)
def test_discord_refuses_these_as_an_emoji(text: str) -> None:
    assert not is_discord_emoji(text), text.encode("unicode_escape")


def test_spaces_around_an_emoji_are_not_part_of_it() -> None:
    assert not is_discord_emoji("🙂 ") and not is_discord_emoji(" 🙂")  # the check is exact ...
    assert convert_to_emoji(" 🙂 ", _guild()) == "🙂"  # ... what a user types is trimmed first


def test_a_couple_with_skin_tones_is_not_too_long() -> None:
    couple = "\U0001f469\U0001f3fb‍❤️‍\U0001f48b‍\U0001f468\U0001f3ff"  # ten characters

    assert len(couple) == 10 and is_discord_emoji(couple)


def test_the_tables_are_sorted_and_do_not_overlap() -> None:
    for table in (emoji_tables._BARE, emoji_tables._WITH_VARIATION_SELECTOR, emoji_tables._TAKE_SKIN_TONE):  # noqa: SLF001
        assert list(table) == sorted(table)
        assert all(start <= end for start, end in table)
        assert all(previous[1] < following[0] for previous, following in zip(table, table[1:], strict=False))


def test_the_character_after_which_a_variation_selector_is_refused() -> None:
    # Discord refuses it after (c), (r), (tm) and after what is shown as an emoji anyway
    for text in ("©️", "®️", "™️", "⌚️", "✅️", "⭐️", "🔥️"):
        assert not is_discord_emoji(text)
    for text in ("❤️", "✔️", "▶️", "☺️", "🕶️"):
        assert is_discord_emoji(text)


def _guild(*emoji_ids: int) -> Guild:
    guild: Any = MagicMock(spec=Guild)
    guild.emojis = tuple(MagicMock(id=emoji_id) for emoji_id in emoji_ids)
    return guild


@pytest.mark.parametrize("text", ACCEPTED_EMOJI)
def test_the_icon_check_lets_those_through(text: str) -> None:
    assert convert_to_emoji(f"  {text} ", _guild()) == text  # spaces around it do not matter


@pytest.mark.parametrize("text", REFUSED_EMOJI)
def test_the_icon_check_refuses_the_others(text: str) -> None:
    assert convert_to_emoji(text, _guild()) is None


def test_an_emoji_of_the_server_is_still_taken_and_one_of_another_server_is_not() -> None:
    guild = _guild(123456789012345678)

    assert convert_to_emoji("<:docs:123456789012345678>", guild) == "<:docs:123456789012345678>"
    assert convert_to_emoji("<a:party:123456789012345678>", guild) == "<a:party:123456789012345678>"
    assert convert_to_emoji("<:docs:987654321098765432>", guild) is None
    assert convert_to_emoji("<broken>", guild) is None


# ------------------------------------------------------------------ links

ACCEPTED_URLS = [
    "https://example.com", "http://example.com", "https://a.co", "https://1.1.1.1", "https://127.0.0.1/x", "https://exa-mple.com", "https://münchen.de",
    "https://ä.de", "https://xn--mnchen-3ya.de", "https://日本.jp", "https://例え.テスト", "https://example.co", "https://example.com.", "https://EXAMPLE.COM",
    "https://example.com:80", "https://example.com:65535", "https://example.com:65536", "https://user@example.com", "https://user:pw@example.com",
    "https://ex--ample.com", "https://a-b.c-d.com", "https://0.com", "https://1a.com", "https://a1.com", "https://x.y.z.example.com", "https://example.museum",
    "https://example.xn--p1ai", "https://example.коми", "https://ex.ample", "HTTP://example.com", "hTTps://example.com", "https://example.com/",
    "https://example.com/ü", "https://example.com/%20", "https://example.com/%zz", "https://example.com?q=1", "https://example.com#x",
    "https://example.com/a?b=c#d", "https://example.com/<>", "https://example.com/{}", "https://example.com/|", "https://127.0.0.1:8080/x",
    "https://discord.com/channels/1/2/3", "https://discord.gg/abc", "https://t.me/x", "https://" + "a" * 63 + ".com", "https://example.com/" + "a" * 491,
]  # fmt: skip
REFUSED_URLS = [
    "https://ex.c", "https://256.1.1.1", "https://999.999.999.999", "https://example.", "https://..example.com", "https://.example.com",
    "https://example..com", "https://-example.com", "https://example-.com", "https://exa_mple.com", "https://ex!ample.com", "https://example.c",
    "https://example.123", "https://example.c0m", "https://" + "a" * 64 + ".com", "https://example.com:0", "https://example.com:abc", "https://example.com:",
    "https://@example.com", "https://example.com@", "https://xn--.com", "https://example.com..", "https://exa*mple.com", "https://exa+mple.com",
    "https://exa~mple.com", "https://www.", "https://-.com", "https://.com", "https://a.-b.com", "https://a.b-.com", "https://a.b_c.com", "https://1.2.3",
    "https://1.2.3.4.5", "https://localhost", "https://a.b", "https://1.1", "ftp://example.com", "mailto:a@example.com", "javascript:alert(1)",
    "steam://run/730", "example.com", "//example.com", "https:/example.com", "https:example.com", "https://", "https:///", "", "   ",
    "https://example.com/a b", "https://exa mple.com",
]  # fmt: skip


@pytest.mark.parametrize("url", ACCEPTED_URLS)
def test_discord_takes_these_links(url: str) -> None:
    assert is_valid_url(url), url


@pytest.mark.parametrize("url", REFUSED_URLS)
def test_discord_refuses_these_links(url: str) -> None:
    assert not is_valid_url(url), url


def test_spaces_around_a_link_do_not_matter() -> None:
    assert is_valid_url("  https://example.com  ")
