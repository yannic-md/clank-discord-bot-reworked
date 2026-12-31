from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Colour, Member
from discord.app_commands import Command
from discord.ui import ActionRow, Button, Container, MediaGallery, Section, TextDisplay, Thumbnail, UserSelect

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.db.repositories.global_chat.user_repository import UserSettings
from core.enums.global_chat import MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import LEVEL_CARD_COLOUR_LEVEL, MAX_LEVEL, RANK_NAME_LEVEL
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.levels.level_menu import CardColourModal, LevelView, card_texts
from features.global_chat.entrypoints.commands.member.member_menu import MenuPage, OverviewView, show_menu
from features.global_chat.entrypoints.commands.member.user_settings import SettingsView
from features.global_chat.levels.curve import total_xp_for
from features.global_chat.levels.experience import UserStats
from features.global_chat.levels.ranks import rank_of
from features.global_chat.previews.status_avatar import AuthorPicture
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN
UNLOCKED: int = total_xp_for(LEVEL_CARD_COLOUR_LEVEL)
NEWCOMER: int = rank_of(1).colour
CHATTER: int = rank_of(LEVEL_CARD_COLOUR_LEVEL).colour
PICTURE = OutgoingFile("avatar.webp", b"drawn")
CARD = OutgoingFile("level.webp", b"card", description="Level 5 - in words")


@pytest.fixture
def drawn_cards(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """The drawing of the card, replaced: what it was asked to draw is kept."""
    draw = MagicMock(return_value=b"card")
    patch_commands(monkeypatch, "draw_level_card", draw)
    return draw


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch, drawn_cards: MagicMock, settings_db: SimpleNamespace) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    connect(runtime, 1, 10)
    runtime.avatars.picture_of = AsyncMock(return_value=AuthorPicture(PICTURE, OutgoingFile("avatar.webp", b"icon")))
    return runtime


def _text(key: str, count: int | None = None, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.level_menu.{key}", count, **variables)


def _menu(key: str) -> str:
    return translate(GERMAN, f"global_chat.menu.{key}")


def _user(user_id: int = 5, name: str = "Alice", *, bot: bool = False) -> Any:
    user = MagicMock(spec=Member)
    user.id = user_id
    user.display_name = name
    user.bot = bot
    user.display_avatar.url = f"https://cdn/{user_id}.png"
    return user


def _earn(runtime: Any, user_id: int, xp: int, messages: int = 1) -> None:
    for number in range(messages):
        runtime.experience.credit(
            MessageRecord(
                user_id * 10_000 + number,
                MessageType.USER,
                user_id,
                1,
                10,
                1,
                "hello",
                None,
                None,
                MessageStatus.PENDING,
                datetime(2026, 12, 7),
                xp=xp if number == 0 else 0,
            )
        )


def _shown(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _picker(view: Any) -> UserSelect[Any]:
    (picker,) = [item for item in view.walk_children() if isinstance(item, UserSelect)]
    return picker


def _pictures(view: Any) -> list[str]:
    """The pictures of a screen: beside the title, or the card below it."""
    urls: list[str] = [item.media.url for item in view.walk_children() if isinstance(item, Thumbnail)]
    for gallery in view.walk_children():
        if isinstance(gallery, MediaGallery):
            urls += [item.media.url for item in gallery.items]
    return urls


def _buttons(view: Any) -> list[str | None]:
    return [item.label for item in view.walk_children() if isinstance(item, Button)]


def _button(view: Any, label: str) -> Button[Any]:
    (button,) = [item for item in view.walk_children() if isinstance(item, Button) and item.label == label]
    return button


def _interaction(*members: Any) -> MagicMock:
    """A command of Alice (id 5) on a server whose other members are `members`."""
    interaction = admin_interaction()
    known = {member.id: member for member in (interaction.user, *members)}
    interaction.guild.get_member.side_effect = known.get
    return interaction


def _edited(interaction: MagicMock) -> Any:
    """What a deferred interaction put into its message: the screen and its files."""
    interaction.response.defer.assert_awaited_once_with()
    return last_await(interaction.edit_original_response).kwargs


async def _open(interaction: MagicMock | None = None) -> Any:
    """What the action shows: the screen and its files."""
    interaction = interaction or _interaction()
    await show_menu(interaction, MenuPage.LEVEL)
    return last_await(interaction.followup.send).kwargs


#
#                                       WHAT THE CARD SAYS
#


def test_the_card_says_level_progress_and_numbers(runtime: Any) -> None:
    texts = card_texts(GERMAN, UserStats(466 + 38, 1200), 2)

    assert (texts.level_label, texts.level, texts.rank) == ("LEVEL", "5", "Neuling")
    assert (texts.place_label, texts.place) == ("PLATZ", "#2")
    assert texts.remaining == _text("card.remaining", xp="97", level=6)
    assert texts.progress == "38 / 135 XP"
    assert texts.stats == (
        ("504", _text("card.total")),
        ("1.200", _text("card.messages")),
        (_text("card.levels", 5), _text("card.next_rank", rank="Plauderer")),
    )


def test_the_card_of_the_last_level_names_no_next_one(runtime: Any) -> None:
    texts = card_texts(GERMAN, UserStats(total_xp_for(MAX_LEVEL) + 5, 3), None)

    assert texts.level == str(MAX_LEVEL) and texts.place == "–"
    assert texts.remaining == _text("card.max_level")
    assert texts.progress.endswith(" XP") and "/" not in texts.progress
    assert texts.stats[2] == (_text("card.top"), _text("card.top_rank"))


@pytest.mark.parametrize(("colour", "drawn"), [(None, CHATTER), (0, 0), (0x5865F2, 0x5865F2)])
async def test_the_card_of_somebody_with_the_perk_is_drawn_in_their_colour(
    runtime: Any, drawn_cards: MagicMock, colour: int | None, drawn: int
) -> None:
    runtime.preferences.settings[5] = UserSettings(5, card_colour=colour)
    _earn(runtime, 5, UNLOCKED)

    sent = await _open()

    assert drawn_cards.call_args.args[2] == drawn
    assert sent["view"].children[0].accent_colour == Colour(drawn)


async def test_the_card_is_drawn_with_the_numbers_and_picture_of_its_user(runtime: Any, drawn_cards: MagicMock) -> None:
    # a colour from a time the rank allowed it does not count without the rank
    runtime.preferences.settings[5] = UserSettings(5, card_colour=0x5865F2)
    _earn(runtime, 5, 53)

    sent = await _open()

    texts, share, accent, portrait, icon = drawn_cards.call_args.args
    assert texts == card_texts(GERMAN, runtime.experience.stats_of(5), 1)
    assert share == pytest.approx(0.5) and accent == NEWCOMER and portrait == b"drawn" and icon is None
    (file,) = sent["files"]
    assert file.filename == "level.webp" and file.description == texts.spoken()
    assert sent["view"].children[0].accent_colour == Colour(NEWCOMER)


async def test_the_card_of_the_last_level_has_a_full_bar(runtime: Any, drawn_cards: MagicMock) -> None:
    _earn(runtime, 5, total_xp_for(MAX_LEVEL) + 5)

    await _open()

    assert drawn_cards.call_args.args[1] == 1.0


#
#                                           THE SCREEN
#


def test_the_screen_shows_the_card_with_the_own_buttons_right_below_it(runtime: Any) -> None:
    view = LevelView(GERMAN, _user(), card=CARD)

    assert view.timeout == 900
    (box,) = view.children
    assert isinstance(box, Container)
    title, gallery, buttons = box.children[:3]
    assert isinstance(title, TextDisplay) and title.content == _text("title", name="Alice")
    assert isinstance(gallery, MediaGallery) and gallery.items[0].description == "Level 5 - in words"
    assert _pictures(view) == ["attachment://level.webp"]
    assert isinstance(buttons, ActionRow)
    assert [cast("Button[Any]", item).label for item in buttons.children] == [_menu("pages.settings"), _text("colour")]
    assert [value.id for value in _picker(view).default_values] == [5]


@pytest.mark.parametrize(("xp", "unlocked"), [(1, False), (UNLOCKED - 1, False), (UNLOCKED, True)])
def test_the_colour_button_works_from_the_rank_on_that_has_the_perk(runtime: Any, xp: int, unlocked: bool) -> None:
    _earn(runtime, 5, xp)

    view = LevelView(GERMAN, _user(), card=CARD)

    assert _button(view, _text("colour")).disabled is not unlocked
    assert _button(view, _text("colour")).style is ButtonStyle.primary
    hint = _text("colour_locked_hint", level=LEVEL_CARD_COLOUR_LEVEL)
    assert (hint in _shown(view)) is not unlocked  # an off button says why
    (box,) = view.children
    assert isinstance(box, Container)
    if not unlocked:
        below = box.children[3]  # right below the buttons
        assert isinstance(below, TextDisplay) and below.content == hint


def test_on_the_card_of_somebody_else_there_are_no_own_buttons(runtime: Any) -> None:
    view = LevelView(GERMAN, _user(6, "Bob"), card=CARD, own=False)

    assert _buttons(view) == [_text("random")]


def test_somebody_of_another_server_is_not_set_in_the_list(runtime: Any) -> None:
    assert _picker(LevelView(GERMAN, _user(), in_server=False)).default_values == []


def test_the_nickname_of_a_user_is_shown(runtime: Any) -> None:
    runtime.preferences.settings[5] = UserSettings(5, nickname="Ali")

    assert _text("title", name="Ali") in _shown(LevelView(GERMAN, _user(), card=CARD))


@pytest.mark.parametrize("bot", [False, True])
def test_somebody_without_experience_and_a_bot_get_a_note(runtime: Any, bot: bool) -> None:
    view = LevelView(GERMAN, _user(7, "Bob", bot=bot), picture=PICTURE, own=False)

    note = _text("bot") if bot else _text("none", name="Bob")
    (box,) = view.children
    assert isinstance(box, Container)
    heading = box.children[0]
    assert isinstance(heading, Section)  # the note stands right below the title, beside the picture
    assert [cast("TextDisplay[Any]", item).content for item in heading.children] == [_text("title", name="Bob"), note]
    assert _pictures(view) == ["attachment://avatar.webp"]
    assert _picker(view).default_values  # the list to look at somebody else stays


async def test_somebody_who_has_not_written_has_the_settings_but_no_card_to_colour(
    runtime: Any, drawn_cards: MagicMock
) -> None:
    sent = await _open()

    assert _buttons(sent["view"]) == [_menu("pages.settings"), _text("random")]
    assert [file.filename for file in sent["files"]] == ["avatar.webp"]
    drawn_cards.assert_not_called()


def test_the_box_ends_with_the_list_of_users_and_the_choice_by_chance(runtime: Any) -> None:
    view = LevelView(GERMAN, _user())

    (box,) = view.children
    assert isinstance(box, Container)
    hint, row, chance = box.children[-3:]
    assert isinstance(hint, TextDisplay) and hint.content == _text("pick_hint")
    assert isinstance(row, ActionRow) and row.children == [_picker(view)]
    assert isinstance(chance, Section) and chance.accessory is view.random_button
    assert [cast("TextDisplay[Any]", item).content for item in chance.children] == [_text("random_none")]
    assert view.random_button.label == _text("random")


@pytest.mark.parametrize(
    ("wrote", "here", "enabled"),
    [([5], [6], False), ([5, 6], [], False), ([5, 6], [6], True), ([6], [6], True)],
    ids=["only oneself wrote", "who else wrote is not on this server", "another member wrote", "only the other one wrote"],
)
async def test_chance_has_something_to_choose_only_among_members_who_wrote(
    runtime: Any, wrote: list[int], here: list[int], enabled: bool
) -> None:
    for user_id in wrote:
        _earn(runtime, user_id, 1)

    view = (await _open(_interaction(*(_user(user_id, "Bob") for user_id in here))))["view"]

    assert view.random_button.disabled is not enabled
    assert _text("random_hint" if enabled else "random_none") in _shown(view)  # an off button says why


async def test_without_a_server_chance_has_nobody(runtime: Any) -> None:
    _earn(runtime, 6, 1)
    interaction = _interaction()
    interaction.guild = None

    assert (await _open(interaction))["view"].random_button.disabled


async def test_choosing_a_user_shows_their_card_in_place(runtime: Any) -> None:
    _earn(runtime, 6, 150)
    bob = _user(6, "Bob")
    view = LevelView(GERMAN, _user(), on_back=AsyncMock())
    picker = _picker(view)
    picker._values = [bob]
    interaction = _interaction(bob)

    await picker.callback(interaction)

    edit = _edited(interaction)
    assert _text("title", name="Bob") in _shown(edit["view"])
    assert [value.id for value in _picker(edit["view"]).default_values] == [6]
    assert _pictures(edit["view"]) == ["attachment://level.webp"]
    assert [file.filename for file in edit["attachments"]] == ["level.webp"]
    assert _buttons(edit["view"]) == [_text("random"), _menu("back")]  # not the own one; the way back stays


async def test_chance_shows_only_another_member_of_this_server_never_oneself(runtime: Any) -> None:
    for user_id in (5, 6, 7, 8):
        _earn(runtime, user_id, 1)
    bob = _user(6, "Bob")  # 7 and 8 wrote from elsewhere and are no members here
    view = LevelView(GERMAN, _user(), others=True)

    for _ in range(20):
        interaction = _interaction(bob)
        await view.random_button.callback(interaction)

        shown = _edited(interaction)["view"]
        assert _text("title", name="Bob") in _shown(shown)
        assert [value.id for value in _picker(shown).default_values] == [6]
    runtime.client.fetch_user.assert_not_called()


async def test_somebody_shown_by_chance_leads_to_neither_them_nor_oneself(runtime: Any) -> None:
    for user_id in (5, 6):
        _earn(runtime, user_id, 1)
    bob = _user(6, "Bob")  # the only other one
    view = LevelView(GERMAN, _user(), others=True)
    interaction = _interaction(bob)

    await view.random_button.callback(interaction)

    shown = _edited(interaction)["view"]
    assert shown.user.id == 6 and shown.random_button.disabled


async def test_chance_draws_the_screen_anew_when_the_others_have_left_meanwhile(runtime: Any) -> None:
    _earn(runtime, 6, 1)
    view = LevelView(GERMAN, _user(), others=True)
    interaction = _interaction()

    await view.random_button.callback(interaction)

    shown = _edited(interaction)["view"]
    assert shown.user.id == 5 and shown.random_button.disabled
    assert _text("random_none") in _shown(shown)
    interaction.followup.send.assert_not_awaited()


@pytest.mark.parametrize("guild", [True, False])
async def test_the_picture_is_drawn_for_the_member_who_carries_the_status(runtime: Any, guild: bool) -> None:
    interaction = _interaction()
    member = _user()
    interaction.guild.get_member.side_effect = {5: member}.get
    if not guild:
        interaction.guild = None

    await _open(interaction)

    runtime.avatars.picture_of.assert_awaited_once_with(member if guild else interaction.user)


async def test_without_a_drawn_picture_the_plain_one_is_beside_the_title(runtime: Any) -> None:
    runtime.avatars.picture_of.return_value = None

    sent = await _open()

    assert sent["files"] == [] and _pictures(sent["view"]) == ["https://cdn/alice.png"]


async def test_without_a_drawn_picture_the_card_is_drawn_without_one(runtime: Any, drawn_cards: MagicMock) -> None:
    runtime.avatars.picture_of.return_value = None
    _earn(runtime, 5, 1)

    await _open()

    assert drawn_cards.call_args.args[3] is None


#
#                                       HOW IT IS REACHED
#


def test_the_command_takes_no_user() -> None:
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat))

    assert len(command.parameters) == 1


async def test_the_command_opens_the_own_level(runtime: Any) -> None:
    _earn(runtime, 5, 1)
    interaction = _interaction()
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat))

    await command.callback(GlobalChatCommands(MagicMock()), interaction, MenuPage.LEVEL.value)  # type: ignore[arg-type]

    interaction.response.send_modal.assert_not_awaited()
    interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    sent = last_await(interaction.followup.send).kwargs
    assert isinstance(sent["view"], LevelView) and sent["view"].user.id == 5
    assert sent["ephemeral"] and [file.filename for file in sent["files"]] == ["level.webp"]


async def test_the_overview_opens_the_own_level_and_takes_the_picture_away_on_the_way_back(runtime: Any) -> None:
    _earn(runtime, 5, 1)
    interaction = _interaction()
    await show_menu(interaction)
    overview = last_await(interaction.response.send_message).kwargs["view"]
    pressed = _interaction()

    await _button(overview, _menu("pages.level")).callback(pressed)

    edit = _edited(pressed)
    assert isinstance(edit["view"], LevelView) and edit["view"].user.id == 5
    assert [file.filename for file in edit["attachments"]] == ["level.webp"]

    returned = _interaction()
    await _button(edit["view"], _menu("back")).callback(returned)

    there = last_await(returned.response.edit_message).kwargs
    assert isinstance(there["view"], OverviewView) and there["attachments"] == []


@pytest.mark.parametrize("from_overview", [False, True])
async def test_the_settings_button_takes_the_place_of_the_card_and_leads_back_to_it(
    runtime: Any, from_overview: bool
) -> None:
    _earn(runtime, 5, 1)
    on_back = AsyncMock() if from_overview else None
    view = LevelView(GERMAN, _user(), card=CARD, on_back=on_back)
    interaction = _interaction()

    await _button(view, _menu("pages.settings")).callback(interaction)

    there = last_await(interaction.response.edit_message).kwargs
    assert isinstance(there["view"], SettingsView) and there["attachments"] == []
    assert there["view"].user is interaction.user

    returned = _interaction()
    await _button(there["view"], _menu("back")).callback(returned)

    again = _edited(returned)
    assert isinstance(again["view"], LevelView) and again["view"].user.id == 5
    assert [file.filename for file in again["attachments"]] == ["level.webp"]
    assert (_menu("back") in _buttons(again["view"])) is from_overview  # as it was before


#
#                                     THE COLOUR OF THE CARD
#


async def _colour_window(on_back: Any = None) -> CardColourModal:
    """The window the colour button opens."""
    view = LevelView(GERMAN, _user(), card=CARD, on_back=on_back)
    interaction = _interaction()
    await _button(view, _text("colour")).callback(interaction)
    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, CardColourModal)
    return modal


async def _typed(modal: CardColourModal, value: str) -> Any:
    """Submit `value` in the window; what the screen shows then."""
    modal.colour_input._value = value
    interaction = _interaction()
    await modal.on_submit(interaction)
    return _edited(interaction)


@pytest.mark.parametrize(("chosen", "default"), [(None, None), (0x5865F2, "#5865f2"), (0, "#000000")])
async def test_the_window_starts_with_the_colour_of_the_user(runtime: Any, chosen: int | None, default: str | None) -> None:
    runtime.preferences.settings[5] = UserSettings(5, card_colour=chosen)

    modal = await _colour_window()

    assert modal.colour_input.default == default and not modal.colour_input.required
    assert modal.title == _text("colour_modal.title")


@pytest.mark.parametrize("value", ["#5865F2", "5865f2", " 0x5865F2 ", "rgb(88, 101, 242)", "rgba(88, 101, 242, 0.5)"])
async def test_a_colour_is_taken_and_the_card_drawn_in_it(
    runtime: Any, settings_db: SimpleNamespace, drawn_cards: MagicMock, value: str
) -> None:
    _earn(runtime, 5, UNLOCKED)

    edit = await _typed(await _colour_window(), value)

    settings_db.set_user_card_colour.assert_awaited_once_with(5, 0x5865F2)
    assert drawn_cards.call_args.args[2] == 0x5865F2
    assert [file.filename for file in edit["attachments"]] == ["level.webp"]
    screen, notice = edit["view"].children
    assert notice.accent_colour == Colour.green() and _shown(edit["view"]).endswith(_text("colour_saved"))


async def test_an_empty_window_brings_the_usual_colour_back(
    runtime: Any, settings_db: SimpleNamespace, drawn_cards: MagicMock
) -> None:
    runtime.preferences.settings[5] = UserSettings(5, card_colour=0x123456)
    _earn(runtime, 5, UNLOCKED)

    edit = await _typed(await _colour_window(on_back=AsyncMock()), "  ")

    settings_db.set_user_card_colour.assert_awaited_once_with(5, None)
    assert drawn_cards.call_args.args[2] == CHATTER
    assert _text("colour_reset") in _shown(edit["view"])
    assert _menu("back") in _buttons(edit["view"])  # the way back stays


@pytest.mark.parametrize("value", ["blue-ish", "#zzzzzz", "1234567", "rgb(300, 0, 0)"])
async def test_something_that_is_no_colour_is_not_taken(runtime: Any, settings_db: SimpleNamespace, value: str) -> None:
    _earn(runtime, 5, UNLOCKED)

    edit = await _typed(await _colour_window(), value)

    settings_db.set_user_card_colour.assert_not_awaited()
    screen, notice = edit["view"].children
    assert notice.accent_colour == Colour.orange() and _text("colour_invalid") in _shown(edit["view"])


async def test_a_colour_that_cannot_be_stored_is_said(runtime: Any, settings_db: SimpleNamespace) -> None:
    settings_db.set_user_card_colour.side_effect = RuntimeError("database down")
    _earn(runtime, 5, UNLOCKED)

    edit = await _typed(await _colour_window(), "#5865F2")

    screen, notice = edit["view"].children
    assert notice.accent_colour == Colour.orange() and _text("colour_failed") in _shown(edit["view"])
    assert runtime.preferences.of(5).card_colour is None


async def test_without_the_rank_only_the_usual_colour_can_be_asked_for(runtime: Any, settings_db: SimpleNamespace) -> None:
    _earn(runtime, 5, 1)  # (a window of a screen from before the rank was lost)

    edit = await _typed(await _colour_window(), "#5865F2")

    settings_db.set_user_card_colour.assert_not_awaited()
    screen, notice = edit["view"].children
    assert notice.accent_colour == Colour.orange()
    assert _text("colour_locked", level=LEVEL_CARD_COLOUR_LEVEL) in _shown(edit["view"])

    edit = await _typed(await _colour_window(), "")

    settings_db.set_user_card_colour.assert_awaited_once_with(5, None)
    assert _text("colour_reset") in _shown(edit["view"])


def test_the_card_of_a_legend_says_what_they_call_their_rank(runtime: Any) -> None:
    stats = UserStats(total_xp_for(RANK_NAME_LEVEL), 3)

    assert card_texts(GERMAN, stats, 1, "Kaffeekönig").rank == "Kaffeekönig"
    assert card_texts(GERMAN, stats, 1).rank == "Legende"
    assert card_texts(GERMAN, UserStats(466, 3), 1, "Kaffeekönig").rank != "Kaffeekönig"  # (not without the rank)
