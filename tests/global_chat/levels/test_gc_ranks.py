import asyncio
import io
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from PIL import Image

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from features.global_chat.config import MAX_LEVEL, MESSAGE_COLOURS, NICKNAME_CHANGE_WAIT_DAYS, RANK_NAME_LEVEL
from features.global_chat.levels import icons as icons_module
from features.global_chat.levels.curve import total_xp_for
from features.global_chat.levels.icons import RankIcons
from features.global_chat.levels.ranks import (
    RANKS,
    bar_colour,
    begins_a_rank,
    card_colour,
    may_name_rank,
    next_rank,
    rank_name_of,
    rank_of,
)
from tests.global_chat.runtime_support import NOW, make_runtime


def test_the_ranks_of_the_chat_and_where_they_begin() -> None:
    assert [(rank.level, rank.key, rank.emoji) for rank in RANKS] == [
        (1, "newcomer", "🌱"),
        (10, "chatter", "💬"),
        (25, "regular", "⭐"),
        (50, "veteran", "🛡️"),
        (80, "elite", "💎"),
        (120, "master", "🔥"),
        (160, "champion", "🏆"),
        (200, "legend", "👑"),
        (250, "mythic", "🌌"),
    ]
    assert len({rank.colour for rank in RANKS}) == len({rank.icon_url for rank in RANKS}) == len(RANKS)


@pytest.mark.parametrize(
    ("level", "key"), [(1, "newcomer"), (9, "newcomer"), (10, "chatter"), (49, "regular"), (50, "veteran"), (250, "mythic")]
)
def test_a_level_has_the_rank_that_began_last(level: int, key: str) -> None:
    assert rank_of(level).key == key


@pytest.mark.parametrize(("level", "following"), [(1, 10), (9, 10), (10, 25), (249, 250), (MAX_LEVEL, None)])
def test_the_next_rank_begins_at_its_level(level: int, following: int | None) -> None:
    rank = next_rank(level)

    assert (None if rank is None else rank.level) == following
    assert not begins_a_rank(level) or level in (1, 10, MAX_LEVEL)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_rank_has_a_name(language: SupportedLanguage) -> None:
    names = [rank.title(language) for rank in RANKS]

    assert len(set(names)) == len(RANKS) and not any(name.startswith("global_chat.") for name in names)


def test_a_higher_rank_never_takes_a_perk_away() -> None:
    factors = [rank.cooldown_factor for rank in RANKS]
    waits = [rank.nickname_wait for rank in RANKS]

    assert factors == sorted(factors, reverse=True) and waits == sorted(waits, reverse=True)
    assert (rank_of(1).cooldown_factor, rank_of(25).cooldown_factor, rank_of(80).cooldown_factor) == (1.0, 0.85, 0.7)
    usual = timedelta(days=NICKNAME_CHANGE_WAIT_DAYS)
    assert (rank_of(1).nickname_wait, rank_of(25).nickname_wait, rank_of(80).nickname_wait) == (
        usual,
        timedelta(days=3),
        timedelta(days=1),
    )


@pytest.mark.parametrize("chosen", [0x123456, 0])
def test_a_colour_of_ones_own_counts_from_the_rank_that_has_the_perk(chosen: int) -> None:
    assert card_colour(9, chosen) == rank_of(9).colour and card_colour(10, chosen) == chosen
    assert bar_colour(49, chosen) == rank_of(49).colour and bar_colour(50, chosen) == chosen
    assert card_colour(50, None) == bar_colour(50, None) == rank_of(50).colour


def test_the_colours_to_choose_from_fit_into_a_list() -> None:
    assert len(MESSAGE_COLOURS) < 25  # (the choice of the rank's colour stands before them)
    assert len({name for name, _sign, _colour in MESSAGE_COLOURS}) == len(MESSAGE_COLOURS)
    assert len({colour for _name, _sign, colour in MESSAGE_COLOURS}) == len(MESSAGE_COLOURS)


def test_the_nickname_wait_of_a_user_is_the_one_of_their_rank() -> None:
    runtime = make_runtime()
    record = MessageRecord(1, MessageType.USER, 5, 1, 10, 1, "hi", None, None, MessageStatus.DISTRIBUTED, NOW)
    runtime.experience.credit(replace(record, xp=total_xp_for(80)))

    assert runtime.preferences.nickname_wait(5) == timedelta(days=1)
    assert runtime.preferences.nickname_wait(6) == timedelta(days=NICKNAME_CHANGE_WAIT_DAYS)


#
#                                       THE PICTURES
#


def _png() -> bytes:
    output = io.BytesIO()
    Image.new("RGBA", (128, 128), (200, 10, 20, 255)).save(output, format="PNG")
    return output.getvalue()


async def test_the_picture_of_a_rank_is_fetched_once() -> None:
    picture = _png()
    fetch = AsyncMock(return_value=picture)
    icons = RankIcons(fetch)

    assert await icons.of(RANKS[0]) == picture
    assert await icons.of(RANKS[0]) == picture

    fetch.assert_awaited_once_with(RANKS[0].icon_url)


@pytest.mark.parametrize(
    "answer",
    [
        aiohttp.ClientError("429, Too Many Requests"),
        OSError("offline"),
        TimeoutError(),
        RuntimeError("closed"),
        b"<html>gone</html>",
    ],
)
async def test_a_picture_that_cannot_be_had_is_asked_for_again(answer: Any) -> None:
    picture = _png()
    icons = RankIcons(AsyncMock(side_effect=[answer, picture]))

    assert await icons.of(RANKS[1]) is None
    assert await icons.of(RANKS[1]) == picture


async def test_a_picture_that_takes_too_long_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(icons_module, "RANK_ICON_TIMEOUT_SECONDS", 0.01)

    async def never(_url: str) -> bytes:
        await asyncio.sleep(1)
        return b""

    assert await RankIcons(AsyncMock(side_effect=never)).of(RANKS[2]) is None


@pytest.mark.parametrize("refused", [False, True])
async def test_a_link_is_asked_under_the_name_of_the_bot(monkeypatch: pytest.MonkeyPatch, refused: bool) -> None:
    # (the host of the pictures answers "429" to the names libraries send by default)
    response = MagicMock(read=AsyncMock(return_value=b"data"))
    response.raise_for_status.side_effect = aiohttp.ClientError("429") if refused else None
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = response
    opened = MagicMock()
    opened.return_value.__aenter__.return_value = session
    monkeypatch.setattr(aiohttp, "ClientSession", opened)

    if refused:
        with pytest.raises(aiohttp.ClientError):
            await icons_module.download("https://i.imgur.com/a.png")
    else:
        assert await icons_module.download("https://i.imgur.com/a.png") == b"data"

    opened.assert_called_once_with(headers={"User-Agent": icons_module.USER_AGENT})
    session.get.assert_called_once_with("https://i.imgur.com/a.png")


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_a_legend_is_called_what_they_chose(language: SupportedLanguage) -> None:
    below = RANK_NAME_LEVEL - 1

    assert rank_of(RANK_NAME_LEVEL).key == "legend"
    assert may_name_rank(RANK_NAME_LEVEL) and not may_name_rank(below)
    assert rank_name_of(RANK_NAME_LEVEL, "Kaffeekönig", language) == "Kaffeekönig"
    assert rank_name_of(RANK_NAME_LEVEL, None, language) == rank_of(RANK_NAME_LEVEL).title(language)
    assert rank_name_of(below, "Kaffeekönig", language) == rank_of(below).title(language)  # (not without the rank)
