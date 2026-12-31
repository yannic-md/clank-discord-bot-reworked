from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, File, SeparatorSpacing
from discord.ui import ActionRow, Button, Container, MediaGallery, Section, Select, Separator, TextDisplay, Thumbnail

from core.db.repositories.global_chat.user_repository import UserSettings
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import MAX_LEVEL, RANK_NAME_LEVEL, RANK_THUMBNAIL_SIZE
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.entrypoints.commands.levels.ranks_menu import RanksView, open_ranks, perks_of, rank_picture
from features.global_chat.levels.ranks import RANKS, rank_of
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import make_runtime

GERMAN = SupportedLanguage.GERMAN
PICTURE = OutgoingFile("ranks.webp", b"picture", description="the ranks")


def _text(key: str, count: int | None = None, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.ranks.{key}", count, **variables)


def _described(heading: str, place: int, level: int) -> str:
    """The text of one rank: its heading with the name in capitals and `level`, and a line for everything it brings."""
    rank = RANKS[place]
    title = _text(heading, emoji=rank.emoji, rank=rank.title(GERMAN).upper(), level=level)
    return "\n".join([title] + [f"-# {perk}" for perk in perks_of(GERMAN, rank)])


def _view(level: int = 27, language: SupportedLanguage = GERMAN, **kwargs: Any) -> RanksView:
    return RanksView(language, level, PICTURE, **kwargs)


def _texts(view: RanksView) -> list[str]:
    return [item.content for item in view.walk_children() if isinstance(item, TextDisplay)]


def _pictures(view: RanksView) -> list[tuple[str, int]]:
    """The picture beside each rank that is described: where it is from and the size it is sent with."""
    sections = [item for item in view.walk_children() if isinstance(item, Section)]
    assert all(isinstance(section.accessory, Thumbnail) for section in sections)
    sent = [section.accessory.to_component_dict() for section in sections]
    return [(picture["media"]["url"], picture["size"]) for picture in sent]


def _picker(view: RanksView) -> Select[Any]:
    (picker,) = (item for item in view.walk_children() if isinstance(item, Select))
    return picker


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    runtime.experience = MagicMock(level_of=MagicMock(return_value=27))
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    return runtime


def test_every_rank_brings_something_the_one_below_does_not() -> None:
    perks = {rank.key: perks_of(GERMAN, rank) for rank in RANKS}

    assert perks == {
        "newcomer": [_text("perks.nickname", 7)],
        "chatter": [_text("perks.card_colour")],
        "regular": [_text("perks.faster", percent=15), _text("perks.nickname", 3)],
        "veteran": [_text("perks.message_colour")],
        "elite": [_text("perks.faster", percent=30), _text("perks.nickname", 1), _text("perks.premium", 3)],
        "master": [_text("perks.badges"), _text("perks.premium", 7)],
        "champion": [_text("perks.early"), _text("perks.premium", 14)],
        "legend": [_text("perks.title")],
        "mythic": [_text("perks.own_badge"), _text("perks.premium", 30)],
    }


def test_the_page_shows_the_picture_and_below_it_the_own_and_the_next_rank() -> None:
    view = _view(27)

    (container,) = (item for item in view.children if isinstance(item, Container))
    assert container.accent_colour == Colour(rank_of(27).colour)
    (gallery,) = (item for item in view.walk_children() if isinstance(item, MediaGallery))
    assert [(item.media.url, item.description) for item in gallery.items] == [("attachment://ranks.webp", "the ranks")]
    assert _texts(view) == [
        _text("title"),
        _text("intro"),
        _described("own", 2, 27),  # (the own level)
        _described("next", 3, 50),  # (where the rank begins)
        _text("pick_hint"),
    ]
    heading, *perks = _texts(view)[2].split("\n")
    assert "`⭐ ~ STAMMGAST`" in heading and "`27`" in heading
    assert perks and all(perk.startswith("-# ") for perk in perks)
    assert _pictures(view) == [(RANKS[place].icon_url, RANK_THUMBNAIL_SIZE) for place in (2, 3)]
    dividers = [item.spacing for item in view.walk_children() if isinstance(item, Separator)]
    assert dividers == [SeparatorSpacing.large] * 3
    before = container.children[container.children.index(gallery) - 1]
    assert isinstance(before, Separator) and before.visible  # (a line parts the picture from the words above it)
    assert [option.value for option in _picker(view).options] == [rank.key for rank in RANKS]
    assert not any(option.default for option in _picker(view).options)
    assert view.timeout == 900


def test_the_highest_rank_has_none_ahead() -> None:
    view = _view(MAX_LEVEL)

    assert _texts(view)[2:-1] == [_described("own", 8, MAX_LEVEL), _text("top")]
    assert _pictures(view) == [(RANKS[8].icon_url, RANK_THUMBNAIL_SIZE)]


@pytest.mark.parametrize(
    ("chosen", "below"),
    [
        ("legend", _described("picked", 7, 200)),
        ("newcomer", _described("picked", 0, 1)),
        ("regular", _described("next", 3, 50)),  # (the own one: the next one is shown again)
    ],
)
async def test_a_chosen_rank_is_shown_below_the_own_one(chosen: str, below: str) -> None:
    view = _view(27)
    picker = _picker(view)
    picker._values = [chosen]
    interaction = admin_interaction()

    await picker.callback(interaction)

    changed = last_await(interaction.response.edit_message).kwargs
    (sent,) = changed["attachments"]
    assert isinstance(sent, File) and sent.filename == "ranks.webp"
    assert view.is_finished()
    assert _texts(changed["view"])[2:-1] == [_described("own", 2, 27), below]
    selected = [option.value for option in _picker(changed["view"]).options if option.default]
    assert selected == ([] if chosen == "regular" else [chosen])


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_rank_of_the_list_is_described_in_its_own_words(language: SupportedLanguage) -> None:
    options = _picker(_view(27, language)).options

    for option, rank in zip(options, RANKS, strict=True):
        assert rank.title(language) in option.label and option.label.endswith(f"Level {rank.level}")
        assert option.description == translate(language, f"global_chat.ranks.about.{rank.key}")
        assert option.description is not None and 0 < len(option.description) <= 100  # (what Discord takes)
    assert len({option.description for option in options}) == len(RANKS)


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("level", [1, 9, 49, MAX_LEVEL])
def test_the_page_is_written_in_every_language(language: SupportedLanguage, level: int) -> None:
    for chosen in (None, RANKS[0], RANKS[-2]):
        view = _view(level, language, chosen=chosen)
        shown = f"{_texts(view)} {[option.to_dict() for option in _picker(view).options]}"

        assert "global_chat." not in shown
        assert all(variable not in shown for variable in ("{percent}", "{count}", "{emoji}", "{rank}", "{level}", "{perk}"))


async def test_the_way_back_is_there_only_when_it_was_opened_from_somewhere() -> None:
    assert not [item for item in _view(1).walk_children() if isinstance(item, Button)]

    on_back = AsyncMock()
    view = _view(1, on_back=on_back)
    (row,) = (item for item in view.children if isinstance(item, ActionRow))
    (back,) = row.children
    assert isinstance(back, Button) and back.label == translate(GERMAN, "global_chat.menu.back")
    interaction = MagicMock()
    await back.callback(interaction)
    on_back.assert_awaited_once_with(interaction)


async def test_the_picture_is_drawn_with_the_pictures_of_all_ranks(runtime: Any) -> None:
    picture = await rank_picture(GERMAN, 27)

    assert picture.filename == "ranks.webp" and picture.data.startswith(b"RIFF")
    assert [call.args[0] for call in runtime.rank_icons.of.await_args_list] == list(RANKS)
    assert picture.description is not None and "Stammgast" in picture.description and "Mythos" in picture.description


async def test_the_jump_to_the_ranks_is_a_new_message(runtime: Any) -> None:
    interaction = admin_interaction()

    await open_ranks(interaction, GERMAN)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    sent = last_await(interaction.followup.send).kwargs
    assert sent["ephemeral"] and [file.filename for file in sent["files"]] == ["ranks.webp"]
    assert _texts(sent["view"])[-2] == _described("next", 3, 50)
    runtime.experience.level_of.assert_called_with(interaction.user.id)


@pytest.mark.usefixtures("runtime")
async def test_from_the_overview_the_ranks_take_its_place() -> None:
    interaction = admin_interaction()

    await open_ranks(interaction, GERMAN, on_back=AsyncMock())

    interaction.response.defer.assert_awaited_once_with()
    replaced = last_await(interaction.edit_original_response).kwargs
    assert [file.filename for file in replaced["attachments"]] == ["ranks.webp"]
    assert [item for item in replaced["view"].walk_children() if isinstance(item, Button)]
    interaction.followup.send.assert_not_awaited()


async def test_a_legend_reads_their_own_name_for_their_rank(runtime: Any) -> None:
    runtime.experience.level_of.return_value = RANK_NAME_LEVEL
    runtime.preferences.settings[5] = UserSettings(5, rank_name="Kaffeekönig")
    interaction = admin_interaction()

    await open_ranks(interaction, GERMAN)

    view = last_await(interaction.followup.send).kwargs["view"]
    own = _text("own", emoji="👑", rank="KAFFEEKÖNIG", level=RANK_NAME_LEVEL)
    assert _texts(view)[2].startswith(own)
    picker = _picker(view)
    picker._values = ["mythic"]
    chosen = admin_interaction()
    await picker.callback(chosen)
    assert _texts(last_await(chosen.response.edit_message).kwargs["view"])[2].startswith(own)  # (and keeps it)
