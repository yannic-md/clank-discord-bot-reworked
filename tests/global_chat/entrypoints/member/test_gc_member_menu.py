from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, Embed, HTTPException
from discord.app_commands import Command
from discord.ui import ActionRow, Button, Container, LayoutView, Select, TextDisplay, View

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import GuildStatus, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.ids import utc_now
from features.global_chat.config import EDIT_WINDOW_SECONDS, RETENTION_DAYS
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.member import member_menu
from features.global_chat.entrypoints.commands.member.member_menu import MenuPage, show_menu
from features.global_chat.entrypoints.commands.sent_messages.my_messages import MessageIdModal, MessagesView
from features.global_chat.entrypoints.commands.sent_messages.own_messages import EditMessageModal
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus
from features.global_chat.message_flow.message_actions import ActionResult, ActionStatus
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN


def _record(
    message_id: int = 100,
    *,
    author_id: int = 5,
    status: MessageStatus = MessageStatus.DISTRIBUTED,
    age: timedelta = timedelta(minutes=5),
    content: str = "hello",
) -> MessageRecord:
    return MessageRecord(message_id, MessageType.USER, author_id, 1, 10, 777, content, None, None, status, utc_now() - age)


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    runtime.store = MagicMock()
    runtime.store.copy_ids = AsyncMock(return_value={})
    runtime.store.message = AsyncMock(return_value=_record())
    runtime.store.message_by_copy = AsyncMock(return_value=CopyLookup(LookupStatus.UNKNOWN))
    runtime.actions = MagicMock()
    runtime.actions.choices = AsyncMock(return_value=[_record(), _record(101, content="second")])
    runtime.avatars.picture_of = AsyncMock(return_value=None)  # (the level page asks for a picture)
    return runtime


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.menu.{key}", **variables)


def _shown(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _button(view: Any, label: str) -> Button[Any]:
    found = [item for item in view.walk_children() if isinstance(item, Button) and item.label == label]
    assert len(found) == 1, label
    return found[0]


def _labels(view: Any) -> list[str | None]:
    return [item.label for item in view.walk_children() if isinstance(item, Button)]


def _select(view: Any) -> Select[Any]:
    found = [item for item in view.walk_children() if isinstance(item, Select)]
    assert len(found) == 1
    return found[0]


async def _open(page: MenuPage | None = None, interaction: MagicMock | None = None) -> Any:
    """The screen the command answers with."""
    interaction = interaction or admin_interaction()
    await show_menu(interaction, page)
    # (a page that takes a moment answers first and sends itself afterwards)
    send = interaction.followup.send if interaction.response.defer.await_count else interaction.response.send_message
    sent = last_await(send).kwargs
    assert sent["ephemeral"] is True
    return sent["view"]


async def _press(button: Button[Any]) -> MagicMock:
    interaction = admin_interaction()
    await button.callback(interaction)
    return interaction


def _replaced_by(interaction: MagicMock) -> Any:
    deferred: bool = bool(interaction.edit_original_response.await_count)
    edit = interaction.edit_original_response if deferred else interaction.response.edit_message
    return last_await(edit).kwargs["view"]


#
#                                       OVERVIEW
#


async def test_the_command_shows_the_overview_with_a_button_to_every_page(runtime: Any) -> None:
    connect(runtime, 1, 10)
    interaction = admin_interaction()
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat))

    await command.callback(GlobalChatCommands(MagicMock()), interaction)  # type: ignore[arg-type]

    view = last_await(interaction.response.send_message).kwargs["view"]
    assert isinstance(view, member_menu.OverviewView) and view.timeout == 900
    assert _labels(view) == [_text(f"pages.{page.value}") for page in MenuPage]
    rows = [item for item in view.walk_children() if isinstance(item, ActionRow)]
    assert [[button.label for button in row.children if isinstance(button, Button)] for row in rows] == [
        [_text(f"pages.{page}") for page in ("settings", "queue", "rules")],
        [_text(f"pages.{page}") for page in ("messages", "level", "ranks")],
    ]
    assert _text("status.connected", channel="<#10>", servers=1) in _shown(view)


def test_the_command_has_an_optional_page() -> None:
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat))

    (action,) = command.parameters
    assert (action.name, action.required) == ("action", False)
    assert [choice.value for choice in action.choices] == [page.value for page in MenuPage]
    assert command.guild_only and command.default_permissions is None  # everybody may use it


@pytest.mark.parametrize(
    ("status", "key"), [(GuildStatus.CLOSED, "closed"), (GuildStatus.BROKEN, "broken"), (None, "not_connected")]
)
async def test_the_overview_says_how_the_chat_of_the_server_is_doing(
    runtime: Any, status: GuildStatus | None, key: str
) -> None:
    if status is not None:
        connect(runtime, 1, 10, status=status)

    view = await _open()

    expected = _text(f"status.{key}", channel="<#10>", servers=len(runtime.registry.active()))
    assert expected in _shown(view)


@pytest.mark.parametrize("page", list(MenuPage))
async def test_every_button_of_the_overview_opens_its_page_and_back_leads_to_the_overview(
    runtime: Any, page: MenuPage
) -> None:
    runtime.queue.snapshot.return_value = SimpleNamespace(pending=0, throughput=0.0, eta_seconds=None)
    runtime.queue.pending_messages = 0
    connect(runtime, 1, 10)
    overview = await _open()

    pressed = await _press(_button(overview, _text(f"pages.{page.value}")))
    opened = _replaced_by(pressed)

    assert isinstance(opened, LayoutView) and not isinstance(opened, member_menu.OverviewView)
    back = await _press(_button(opened, _text("back")))
    assert isinstance(_replaced_by(back), member_menu.OverviewView)


@pytest.mark.parametrize("page", list(MenuPage))
async def test_the_action_jumps_to_its_page_which_has_no_way_back(runtime: Any, page: MenuPage) -> None:
    runtime.queue.snapshot.return_value = SimpleNamespace(pending=0, throughput=0.0, eta_seconds=None)
    runtime.queue.pending_messages = 0

    view = await _open(page)

    assert not isinstance(view, member_menu.OverviewView)
    assert _text("back") not in _labels(view)


async def _from_overview(page: MenuPage) -> Any:
    """The page a button of the overview opens."""
    pressed = await _press(_button(await _open(), _text(f"pages.{page.value}")))
    return _replaced_by(pressed)


async def test_the_way_back_stays_while_a_message_is_chosen_and_deleted(runtime: Any) -> None:
    runtime.actions.delete_own = AsyncMock(return_value=ActionResult(ActionStatus.DONE))
    picker = _select(await _from_overview(MenuPage.MESSAGES))
    picker._values = ["100"]
    picked = admin_interaction()
    await picker.callback(picked)
    chosen = _replaced_by(picked)

    deleted = await _press(_button(chosen, _text("messages.delete")))

    assert _labels(chosen)[-2:] == [_text("back"), _text("messages.find")]  # the way back comes first
    assert _text("back") in _labels(last_await(deleted.edit_original_response).kwargs["view"])


@pytest.mark.usefixtures("settings_db")
async def test_the_way_back_stays_when_a_setting_is_changed(runtime: Any) -> None:
    opened = await _from_overview(MenuPage.SETTINGS)

    on = translate(GERMAN, "global_chat.settings.on")
    switch = next(item for item in opened.walk_children() if isinstance(item, Button) and item.label == on)
    changed = await _press(switch)

    assert _text("back") in _labels(_replaced_by(changed))


# noinspection PyUnresolvedReferences
async def test_the_team_has_its_button_beside_the_way_back(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(member_menu, "is_global_team", lambda _: True)
    edit = translate(GERMAN, "global_chat.rules.edit.button")

    assert _labels(await _from_overview(MenuPage.RULES)) == [edit, _text("back")]

    embed = Embed(title="House rules")
    monkeypatch.setattr(runtime.rules, "embeds", lambda _: SimpleNamespace(content="", embeds=[embed]))
    pressed = await _press(_button(await _open(), _text("pages.rules")))
    assert _labels(last_await(pressed.followup.send).kwargs["view"]) == [edit, _text("back")]


#
#                                       RULES OF EMBEDS
#


@pytest.mark.parametrize("failure", [None, HTTPException(SimpleNamespace(status=404, reason="x"), "gone")])
async def test_rules_of_embeds_are_a_new_message_and_so_is_the_way_back(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, failure: Exception | None
) -> None:
    embed = Embed(title="House rules", description="Be kind")
    monkeypatch.setattr(runtime.rules, "embeds", lambda _: SimpleNamespace(content="", embeds=[embed]))
    overview = await _open()

    pressed = admin_interaction()
    pressed.delete_original_response.side_effect = failure  # (an old message that is gone already is no problem)
    await _button(overview, _text("pages.rules")).callback(pressed)

    pressed.response.edit_message.assert_not_awaited()  # components cannot become embeds
    pressed.delete_original_response.assert_awaited_once_with()
    sent = last_await(pressed.followup.send).kwargs
    assert sent["ephemeral"] is True and sent["embeds"] == [embed]
    view = sent["view"]
    assert isinstance(view, View) and view.timeout == 900

    (back,) = view.children
    assert isinstance(back, Button) and back.label == _text("back")
    returned = await _press(back)
    returned.response.edit_message.assert_not_awaited()
    assert isinstance(last_await(returned.followup.send).kwargs["view"], member_menu.OverviewView)


async def test_rules_of_embeds_the_action_jumps_to_are_only_the_rules(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    embed = Embed(title="House rules")
    monkeypatch.setattr(runtime.rules, "embeds", lambda _: SimpleNamespace(content="", embeds=[embed]))
    interaction = admin_interaction()

    await show_menu(interaction, MenuPage.RULES)

    interaction.response.send_message.assert_awaited_once_with(embeds=[embed], ephemeral=True)


#
#                                       MY MESSAGES
#


async def test_the_messages_of_the_user_are_offered_in_a_list(runtime: Any) -> None:
    view = await _open(MenuPage.MESSAGES)

    assert isinstance(view, MessagesView)
    assert [option.value for option in _select(view).options] == ["100", "101"]
    assert _labels(view) == [_text("messages.find")]  # nothing to do before one is chosen


async def test_a_user_without_messages_is_told_so(runtime: Any) -> None:
    runtime.actions.choices = AsyncMock(return_value=[])

    view = await _open(MenuPage.MESSAGES)

    assert _text("messages.none") in _shown(view)
    assert not [item for item in view.walk_children() if isinstance(item, Select)]


async def _choose(runtime: Any, record: MessageRecord | None) -> Any:
    """Choose the first message of the list; `record` is what the store knows about it."""
    view = await _open(MenuPage.MESSAGES)
    runtime.store.message = AsyncMock(return_value=record)
    picker = _select(view)
    picker._values = ["100"]  # what Discord sends back
    interaction = admin_interaction()
    await picker.callback(interaction)
    return _replaced_by(interaction)


async def test_a_chosen_message_is_shown_with_its_buttons(runtime: Any) -> None:
    view = await _choose(runtime, _record(content="two\nlines `here`"))

    assert _text("messages.selected", text="two lines 'here'") in _shown(view)
    assert [option.default for option in _select(view).options] == [True, False]
    assert not _button(view, _text("messages.edit")).disabled
    assert not _button(view, _text("messages.delete")).disabled


@pytest.mark.parametrize(
    "record",
    [_record(age=timedelta(seconds=EDIT_WINDOW_SECONDS + 5)), _record(status=MessageStatus.PENDING, content="")],
)
async def test_a_message_that_cannot_be_edited_any_more_says_so(runtime: Any, record: MessageRecord) -> None:
    view = await _choose(runtime, record)

    assert _button(view, _text("messages.edit")).disabled
    assert _text("messages.no_edit", minutes=EDIT_WINDOW_SECONDS // 60) in _shown(view)


@pytest.mark.parametrize("record", [None, _record(status=MessageStatus.DELETED)])
async def test_a_message_that_is_gone_is_told(runtime: Any, record: MessageRecord | None) -> None:
    view = await _choose(runtime, record)

    assert translate(GERMAN, "global_chat.actions.not_found", days=RETENTION_DAYS) in _shown(view)
    assert _labels(view) == [_text("messages.find")]


async def test_edit_opens_the_form_with_the_text(runtime: Any) -> None:
    view = await _choose(runtime, _record(content="mine"))

    pressed = await _press(_button(view, _text("messages.edit")))

    modal = last_await(pressed.response.send_modal).args[0]
    assert isinstance(modal, EditMessageModal) and modal.text_input.default == "mine"


@pytest.mark.parametrize(
    ("status", "left", "colour"),
    [(ActionStatus.DONE, ["101"], Colour.green()), (ActionStatus.NOT_YOURS, ["100", "101"], Colour.orange())],
)
async def test_delete_removes_the_message_and_shows_what_is_left(
    runtime: Any, status: ActionStatus, left: list[str], colour: Colour
) -> None:
    runtime.actions.delete_own = AsyncMock(return_value=ActionResult(status))
    view = await _choose(runtime, _record())

    pressed = await _press(_button(view, _text("messages.delete")))

    pressed.response.defer.assert_awaited_once_with()
    runtime.actions.delete_own.assert_awaited_once_with(5, 100)
    shown = last_await(pressed.edit_original_response).kwargs["view"]
    assert [option.value for option in _select(shown).options] == left
    notice = cast("Container[Any]", shown.children[-1])
    assert notice.accent_colour == colour


async def _find(runtime: Any, record: MessageRecord | None, typed: str = "100") -> Any:
    """Press "by link or ID" and send the window with `typed`."""
    view = await _open(MenuPage.MESSAGES)
    asked = await _press(_button(view, _text("messages.find")))
    modal = last_await(asked.response.send_modal).args[0]
    assert isinstance(modal, MessageIdModal)
    modal.link_input._value = typed
    runtime.store.message = AsyncMock(return_value=record)
    interaction = admin_interaction()
    await modal.on_submit(interaction)
    return _replaced_by(interaction)


async def test_a_message_that_is_not_in_the_list_is_found_by_its_id(runtime: Any) -> None:
    view = await _find(runtime, _record(555, content="old one"), "555")

    assert _text("messages.selected", text="old one") in _shown(view)


@pytest.mark.parametrize(
    ("record", "problem"),
    [
        (None, ActionStatus.NOT_FOUND),
        (_record(status=MessageStatus.DELETED), ActionStatus.NOT_FOUND),
        (_record(author_id=6), ActionStatus.NOT_YOURS),
    ],
)
async def test_a_message_that_cannot_be_chosen_is_explained(
    runtime: Any, record: MessageRecord | None, problem: ActionStatus
) -> None:
    view = await _find(runtime, record)

    key = "not_yours" if problem is ActionStatus.NOT_YOURS else "not_found"
    assert translate(GERMAN, f"global_chat.actions.{key}", days=RETENTION_DAYS) in _shown(view)
    assert not [item for item in view.walk_children() if isinstance(item, ActionRow) and len(item.children) == 3]
