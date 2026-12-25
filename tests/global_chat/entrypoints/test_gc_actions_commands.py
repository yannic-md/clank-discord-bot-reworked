from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import AppCommandType, Colour, SeparatorSpacing
from discord.app_commands import Command
from discord.ui import Section, TextDisplay

from core.db.repositories.global_chat.message_repository import DeliveryRecord, MessageRecord
from core.discord_api.limits import MAX_CONTEXT_MENU_MESSAGE_COMMANDS, MAX_CONTEXT_MENU_NAME, MAX_MODAL_TEXTINPUT_LABEL
from core.enums.global_chat import (
    DeliveryStatus,
    GuildStatus,
    MessageDesign,
    MessageStatus,
    MessageType,
    QueuePriority,
)
from core.enums.language import SupportedLanguage
from core.i18n.translator import lookup, translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.ids import utc_now
from features.global_chat.config import (
    AUTOCOMPLETE_MESSAGES,
    EDIT_WINDOW_SECONDS,
    MESSAGE_MAX_LENGTH,
    QUEUE_ACCENT_COLOUR,
    QUEUE_BUSY_ACCENT_COLOUR,
    QUEUE_BUSY_ETA_SECONDS,
    QUEUE_BUSY_PENDING,
    QUEUE_FULL_ACCENT_COLOUR,
    QUEUE_MAX_ETA_SECONDS,
    QUEUE_MAX_PENDING,
    QUEUE_OWN_MESSAGES_SHOWN,
    RETENTION_DAYS,
)
from features.global_chat.delivery.jobs import DeliveryAction, DeliveryJob
from features.global_chat.delivery.metrics import MetricsSnapshot
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.delivery.queue_status import OwnMessage, eta_text, load_colour, queue_view, shorten_text
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.message_finder import find_message, when_text
from features.global_chat.entrypoints.commands.own_messages import ACTION_PARAMETER, EditMessageModal, action_text
from features.global_chat.message_flow import message_actions as actions_module
from features.global_chat.message_flow import store as store_module
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus
from features.global_chat.message_flow.message_actions import ActionResult, ActionStatus, MessageActions
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, LinkCard, ReplyPreview
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.safety.guards import Verdict
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.command_support import patch_commands
from tests.global_chat.queue_support import ScriptedSender, last_await, make_queue, settle
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


def _record(
    message_id: int = 100,
    *,
    author_id: int | None = 5,
    status: MessageStatus = MessageStatus.DISTRIBUTED,
    age: timedelta = timedelta(minutes=5),
    message_type: MessageType = MessageType.USER,
    content: str = "hello",
    attachments: list[dict[str, Any]] | None = None,
) -> MessageRecord:
    return MessageRecord(
        message_id, message_type, author_id, 1, 10, 777, content, attachments, None, status, utc_now() - age
    )


#
#                                       STORE
#


# noinspection PyUnresolvedReferences
async def test_a_message_that_is_not_written_yet_is_found_in_the_buffer_as_it_is_by_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store_module, "get_message", database := AsyncMock(return_value="from the database"))
    store = MessageStore()
    store.add_message(_record(1, status=MessageStatus.PENDING))
    store.add_message(_record(2, status=MessageStatus.PENDING))
    store.mark_distributed(2)

    first, second = await store.message(1), await store.message(2)

    assert (first.status, second.status) == (MessageStatus.PENDING, MessageStatus.DISTRIBUTED)  # type: ignore[union-attr]
    fallback: Any = await store.message(3)
    assert fallback == "from the database"
    database.assert_awaited_once_with(3)


# noinspection PyUnresolvedReferences
async def test_the_copies_of_a_message_are_the_written_ones_and_the_waiting_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    written = DeliveryRecord(100, 1, 10, 900, DeliveryStatus.SENT, NOW)
    replaced = DeliveryRecord(100, 2, 20, None, DeliveryStatus.QUEUED, None)
    monkeypatch.setattr(store_module, "get_deliveries", AsyncMock(return_value=[written, replaced]))
    store = MessageStore()
    newer = DeliveryRecord(100, 2, 20, 901, DeliveryStatus.SENT, NOW)
    store.add_delivery(newer)
    store.add_delivery(DeliveryRecord(999, 3, 30, 5, DeliveryStatus.SENT, NOW))  # another message

    assert sorted((d.guild_id, d.webhook_message_id) for d in await store.deliveries_of(100)) == [(1, 900), (2, 901)]


#
#                                       ACTIONS
#


class Harness:
    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sender = ScriptedSender()
        self.queue, _ = make_queue(self.sender, workers=4)
        self.runtime = make_runtime()
        connect(self.runtime, 1, 10, language=ENGLISH)
        connect(self.runtime, 2, 20, language=GERMAN)
        connect(self.runtime, 3, 30, language=ENGLISH, status=GuildStatus.BROKEN)
        self.records: dict[int, MessageRecord] = {}
        self.copies: list[DeliveryRecord] = []
        self.store = MagicMock()
        self.store.message = AsyncMock(side_effect=lambda message_id: self.records.get(message_id))
        self.store.deliveries_of = AsyncMock(side_effect=lambda message_id: self.copies)
        self.store.flush = AsyncMock()
        self.store.message_before = AsyncMock(return_value=None)
        self.rebuilder = MagicMock()
        rebuilt = ChatMessage(100, ChatAuthor(5, "Alice", None), "text", reply=ReplyPreview("Bob", "q"))
        self.rebuilder.chat = AsyncMock(return_value=rebuilt)
        self.actions = MessageActions(self.runtime.registry, self.store, self.queue, self.rebuilder)
        self.edited = AsyncMock()
        self.deleted = AsyncMock()
        monkeypatch.setattr(actions_module, "record_edit", self.edited)
        monkeypatch.setattr(actions_module, "record_deletion", self.deleted)
        monkeypatch.setattr(
            actions_module,
            "render_message",
            lambda design, chat, language, *_, **__: f"{design.value} in {language.value}, avatar {chat.avatar_attached}",
        )
        self.queue.start()

    def add(self, record: MessageRecord, *copies: tuple[int, int | None, DeliveryStatus]) -> None:
        self.records[record.id] = record
        self.copies = [DeliveryRecord(record.id, g, 10 * g, c, s, NOW) for g, c, s in copies]


@pytest.fixture
async def harness(monkeypatch: pytest.MonkeyPatch) -> Any:
    harness = Harness(monkeypatch)
    yield harness
    await harness.queue.stop()


SENT = DeliveryStatus.SENT


@pytest.mark.parametrize(
    ("record", "status"),
    [
        (None, ActionStatus.NOT_FOUND),
        (_record(status=MessageStatus.DELETED), ActionStatus.NOT_FOUND),
        (_record(message_type=MessageType.SERVER_JOIN), ActionStatus.NOT_FOUND),
        (_record(author_id=6), ActionStatus.NOT_YOURS),
    ],
)
async def test_a_message_that_is_missing_or_not_the_users_cannot_be_changed(
    harness: Harness, record: Any, status: ActionStatus
) -> None:
    if record is not None:
        harness.add(record)

    assert await harness.actions.delete_own(5, 100) == ActionResult(status)
    assert await harness.actions.edit_own(5, 100, "new") == ActionResult(status)
    harness.deleted.assert_not_awaited()
    harness.edited.assert_not_awaited()


async def test_deleting_marks_the_message_takes_back_what_did_not_start_and_deletes_the_copies(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT), (2, 901, SENT), (3, 902, SENT), (4, None, DeliveryStatus.FAILED))

    assert await harness.actions.delete_own(5, 100) == ActionResult(ActionStatus.DONE)
    await settle()

    assert last_await(harness.deleted).args[:3] == (100, 5, "user")
    harness.store.flush.assert_awaited()  # a message that was just sent is in the database before it is marked
    deletions = [job for job in harness.sender.delivered if job.action is DeliveryAction.DELETE]
    assert sorted((job.guild_id, job.copy_id) for job in deletions) == [(1, 900), (2, 901)]  # not the broken server
    assert all(job.priority is QueuePriority.OWN_EDIT_DELETE for job in deletions)


async def test_a_copy_that_is_on_its_way_is_deleted_as_soon_as_it_exists(harness: Harness) -> None:
    harness.add(_record())
    gate = harness.sender.hold(1, 100)
    harness.queue.enqueue_batch(100, [__import__("tests.global_chat.queue_support", fromlist=["job"]).job(1, 100)])
    await settle()  # the send to server 1 is running

    await harness.actions.delete_own(5, 100)
    await settle()
    assert [job.action for job in harness.sender.delivered] == [DeliveryAction.SEND]

    gate.set()
    await settle()
    assert [job.action for job in harness.sender.delivered] == [DeliveryAction.SEND, DeliveryAction.DELETE]


# noinspection PyUnresolvedReferences
async def test_the_choices_are_the_users_messages_that_are_on_all_servers_or_on_their_way_and_for_an_edit_still_in_time(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh = _record(1, age=timedelta(minutes=5))
    old = _record(2, age=timedelta(seconds=EDIT_WINDOW_SECONDS + 60))
    pending = _record(3, status=MessageStatus.PENDING)
    system = _record(4, message_type=MessageType.SERVER_JOIN)
    listing = AsyncMock(return_value=[fresh, old, pending, system])
    monkeypatch.setattr(actions_module, "messages_of_user", listing)

    assert [r.id for r in await harness.actions.choices(5, editable_only=False)] == [1, 2, 3]  # 3 is still being sent
    assert [r.id for r in await harness.actions.choices(5, editable_only=True)] == [1, 3]
    listing.assert_awaited_with(5, AUTOCOMPLETE_MESSAGES)


async def test_an_edit_stores_the_text_and_edits_every_copy_in_the_language_of_its_server(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT), (2, 901, SENT), (3, 902, SENT))

    result = await harness.actions.edit_own(5, 100, "  new <@123> text  ")
    await settle()

    assert result == ActionResult(ActionStatus.DONE)
    assert last_await(harness.edited).args[:2] == (100, "new @user text")
    kwargs = last_await(harness.rebuilder.chat).kwargs
    assert (kwargs["content"], kwargs["for_edit"], kwargs["with_reply"]) == ("new @user text", True, True)
    assert "edited" not in kwargs  # Discord marks a changed message itself
    edits = {job.guild_id: (job.copy_id, job.payload) for job in harness.sender.delivered}
    assert edits == {  # the broken server is left out; each copy keeps the design it was sent in
        1: (900, "classic in en, avatar False"),
        2: (901, "classic in de, avatar False"),
    }


# noinspection PyUnresolvedReferences
async def test_an_edit_keeps_the_line_of_a_message_that_goes_on_after_one_of_its_author(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[bool] = []
    monkeypatch.setattr(actions_module, "render_message", lambda _, chat, *__, **___: drawn.append(chat.follows_author))
    harness.add(_record(), (1, 900, SENT))
    harness.store.message_before.return_value = _record(99, age=timedelta(seconds=30))

    await harness.actions.edit_own(5, 100, "new")
    await settle()

    assert drawn == [True]
    harness.store.message_before.assert_awaited_once_with(100)


async def test_a_deleted_message_is_not_remembered_as_the_one_above_the_next(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT))

    await harness.actions.delete_own(5, 100)

    harness.store.forget.assert_called_once_with(100)


async def test_an_edit_keeps_the_design_of_every_copy_even_if_the_server_chose_another_one(harness: Harness) -> None:
    harness.runtime.registry.set_design(1, MessageDesign.CLASSIC)  # chosen after the message was sent
    harness.add(_record(), (1, 900, SENT), (2, 901, SENT))
    harness.copies[0] = replace(harness.copies[0], design=MessageDesign.CONTAINER, status_avatar=True)

    await harness.actions.edit_own(5, 100, "new")
    await settle()

    edits = {job.guild_id: job.payload for job in harness.sender.delivered}
    assert edits == {1: "container in en, avatar True", 2: "classic in de, avatar False"}


async def test_an_edit_of_a_copy_that_is_still_on_its_way_keeps_the_design_and_picture_it_is_sent_with(
    harness: Harness,
) -> None:
    harness.add(_record())
    gate = harness.sender.hold(1, 100)
    sent = OutgoingMessage(design=MessageDesign.CLASSIC, status_avatar=True)
    harness.queue.enqueue_batch(100, [DeliveryJob(1, 100, DeliveryAction.SEND, QueuePriority.USER_MESSAGE, sent)])
    await settle()  # the send is running
    harness.runtime.registry.set_design(1, MessageDesign.CONTAINER)  # chosen meanwhile

    await harness.actions.edit_own(5, 100, "new")
    gate.set()
    await settle()

    assert [job.payload for job in harness.sender.delivered] == [sent, "classic in en, avatar True"]


@pytest.mark.parametrize(
    ("record", "status"),
    [
        (_record(status=MessageStatus.PENDING), ActionStatus.PENDING),
        (_record(age=timedelta(seconds=EDIT_WINDOW_SECONDS + 1)), ActionStatus.TOO_OLD),
    ],
)
async def test_a_message_that_is_still_on_its_way_or_too_old_cannot_be_edited(
    harness: Harness, record: Any, status: ActionStatus
) -> None:
    harness.add(record)

    assert await harness.actions.edit_own(5, 100, "new") == ActionResult(status)
    harness.edited.assert_not_awaited()


async def test_a_new_text_has_to_pass_the_same_checks_as_a_message(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT))
    refusal = Verdict("busy")
    harness.actions.text_checks.extend([AsyncMock(return_value=None), AsyncMock(return_value=refusal)])

    assert await harness.actions.edit_own(5, 100, "bad words") == ActionResult(ActionStatus.REJECTED, refusal)

    assert last_await(harness.actions.text_checks[0]).args == ("bad words", 5)
    harness.edited.assert_not_awaited()


async def test_an_edit_cannot_make_a_link_with_a_text_of_its_own(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT))

    result = await harness.actions.edit_own(5, 100, "see [Steam](https://other.example)")

    assert result.status is ActionStatus.DONE
    assert last_await(harness.edited).args[:2] == (100, "see [Steam]\u200b(https://other.example)")


async def test_an_edit_may_not_make_a_message_longer_than_a_message_may_be(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT))
    check = AsyncMock(return_value=None)
    harness.actions.text_checks.append(check)

    result = await harness.actions.edit_own(5, 100, "x" * MESSAGE_MAX_LENGTH + " ")  # (a space at the end does not count)
    too_long = await harness.actions.edit_own(5, 100, "x" * (MESSAGE_MAX_LENGTH + 1))

    assert result.status is ActionStatus.DONE
    assert too_long == ActionResult(ActionStatus.REJECTED, Verdict("too_long", {"limit": MESSAGE_MAX_LENGTH}))
    check.assert_awaited_once()  # the checks of the text were not even asked for the one that is too long


async def test_an_edit_may_not_leave_a_message_empty_unless_it_has_media(harness: Harness) -> None:
    harness.add(_record(content=""))
    assert await harness.actions.edit_own(5, 100, "   ") == ActionResult(ActionStatus.REJECTED, Verdict("empty"))

    harness.add(_record(content="", attachments=[{"kind": "file", "filename": "a.png"}]))
    assert (await harness.actions.edit_own(5, 100, "   ")).status is ActionStatus.DONE


#
#                                       QUEUE STATUS
#


def _snapshot(**changes: Any) -> MetricsSnapshot:
    values: dict[str, Any] = {
        "pending": 0,
        "pending_by_priority": dict.fromkeys(QueuePriority, 0),
        "throughput": 0.0,
        "eta_seconds": None,
        "first_delivery_p50": None,
        "first_delivery_p95": None,
        "last_delivery_p50": None,
        "last_delivery_p95": None,
    }
    values.update(changes)
    return MetricsSnapshot(**values)


def _text(view: Any) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


ARROW1, ARROW2 = "<:arrow1:893218080090640455>", "<:arrow2:893217987396513853>"
BLUE, YELLOW, RED = QUEUE_ACCENT_COLOUR, QUEUE_BUSY_ACCENT_COLOUR, QUEUE_FULL_ACCENT_COLOUR


def test_the_time_it_takes_is_a_sentence_in_seconds_or_minutes() -> None:
    assert eta_text(ENGLISH, 0.2) == f"{ARROW1}About `1` second left until all messages are delivered."
    assert eta_text(ENGLISH, 42) == f"{ARROW1}About `42` seconds left until all messages are delivered."
    assert eta_text(ENGLISH, 60) == f"{ARROW1}About `1` minute left until all messages are delivered."
    assert eta_text(ENGLISH, 61) == f"{ARROW1}About `2` minutes left until all messages are delivered."
    assert eta_text(GERMAN, 1) == f"{ARROW1}Noch etwa `1` Sekunde, bis alle Nachrichten zugestellt sind."
    assert eta_text(GERMAN, 600) == f"{ARROW1}Noch etwa `10` Minuten, bis alle Nachrichten zugestellt sind."


def _sections(view: Any) -> tuple[Any, Any]:
    (container,) = view.children
    return container, [child for child in container.children if isinstance(child, Section)]


def test_the_queue_is_built_as_the_template_says() -> None:
    snapshot = _snapshot(pending=5, throughput=0.5, eta_seconds=10.0)

    view = queue_view(GERMAN, snapshot, [OwnMessage("..", 12, 0, 5)], messages=5, servers=7)

    container, (load, mine) = _sections(view)
    assert container.accent_colour == Colour(0x4BCFFA) == Colour(4968442)
    assert [type(child).__name__ for child in container.children] == [
        "TextDisplay",
        "TextDisplay",
        "Separator",
        "Section",
        "Separator",
        "Section",
    ]
    title, intro, first, _, second, _ = container.children
    assert title.content == "## <a:News:812748670235443250>  - Global Chat's Warteschlange"
    assert intro.content == (
        f"{ARROW2} Unten siehst du einige nützliche Informationen darüber, wie **ausgelastet der Global-Chat** aktuell ist "
        "und wann **deine Nachricht** alle aktivierten Global-Chats auf anderen Discord-Servern erreicht."
    )
    assert [(sep.visible, sep.spacing) for sep in (first, second)] == [(True, SeparatorSpacing.large)] * 2
    assert load.children[0].content == (
        "### AUSLASTUNG & GESCHWINDIGKEIT\n"
        f"{ARROW2} Es warten `5` Nachrichten darauf, auf `7` Servern zugestellt zu werden.\n"
        "\n"
        f"{ARROW1}Noch etwa `10` Sekunden, bis alle Nachrichten zugestellt sind.\n"
        f"{ARROW1}Die aktuelle Geschwindigkeit liegt bei `0.5` Zustellungen pro Sekunde."
    )
    assert (load.accessory.media.url, load.accessory.description) == (
        "https://i.imgur.com/B9rwOjb.png",
        "Auslastung & Geschwindigkeit",
    )
    assert mine.children[0].content == (
        "### DEINE NACHRICHT\n"
        f"{ARROW2} Deine Nachricht `..` befindet sich an der `12.` Position in der Warteschlange und wurde bisher an `0` "
        "von `5` Servern zugestellt."
    )
    assert (mine.accessory.media.url, mine.accessory.description) == ("https://i.imgur.com/JgVSF4F.png", "Email")


@pytest.mark.parametrize(
    ("pending", "eta", "colour"),
    [
        (0, None, BLUE),  # nothing waits
        (40, None, BLUE),  # (no estimate yet: a small queue is not busy)
        (5, 0.5, BLUE),
        (50, QUEUE_BUSY_ETA_SECONDS, BLUE),  # (exactly the line is not over it)
        (50, QUEUE_BUSY_ETA_SECONDS + 0.1, YELLOW),
        (50, QUEUE_MAX_ETA_SECONDS, YELLOW),
        (50, QUEUE_MAX_ETA_SECONDS + 0.1, RED),  # new messages are held back from here on
        (QUEUE_BUSY_PENDING - 1, None, BLUE),
        (QUEUE_BUSY_PENDING, None, YELLOW),  # (many wait, and there is nothing to tell the time from)
        (QUEUE_BUSY_PENDING, 2.0, YELLOW),
        (QUEUE_MAX_PENDING - 1, None, YELLOW),
        (QUEUE_MAX_PENDING, None, RED),
        (QUEUE_MAX_PENDING, 2.0, RED),
        (10, 600.0, RED),
    ],
)
def test_the_queue_message_is_blue_yellow_or_red_by_how_busy_the_chat_is(
    pending: int, eta: float | None, colour: int
) -> None:
    snapshot = _snapshot(pending=pending, throughput=1.0 if eta is not None else 0.0, eta_seconds=eta)

    assert load_colour(snapshot) == colour
    view = queue_view(ENGLISH, snapshot, [], messages=1, servers=3)
    assert view.children[0].accent_colour == Colour(colour)  # type: ignore[attr-defined]


def test_the_colours_are_blue_yellow_and_red() -> None:
    assert (BLUE, YELLOW, RED) == (0x4BCFFA, 0xFECA57, 0xEE5253)  # (the red of the locks and the rules)


def test_one_message_for_one_server_is_said_in_the_singular() -> None:
    view = queue_view(GERMAN, _snapshot(pending=1, throughput=1.0, eta_seconds=1.0), [], messages=1, servers=1)

    assert f"{ARROW2} Es wartet `1` Nachricht darauf, auf `1` Server zugestellt zu werden." in _text(view)


def test_an_empty_queue_says_so_and_names_no_speed() -> None:
    text = _text(queue_view(ENGLISH, _snapshot(), [], messages=0, servers=5))

    assert f"{ARROW2} The queue is empty - messages are delivered right away." in text
    assert "speed" not in text
    assert "waiting" not in text


def test_the_number_of_messages_is_what_counts_not_the_deliveries_they_make() -> None:
    text = _text(queue_view(ENGLISH, _snapshot(pending=15, throughput=3.0, eta_seconds=5.0), [], messages=3, servers=5))

    assert "`3` messages are waiting to be delivered to `5` servers." in text
    assert "15" not in text


def test_without_a_throughput_there_is_no_estimate() -> None:
    text = _text(queue_view(GERMAN, _snapshot(pending=5), [], messages=1, servers=5))

    assert f"{ARROW1}Für eine Schätzung gibt es noch nicht genug Daten." in text
    assert "Geschwindigkeit" not in text.split("AUSLASTUNG")[1].split("DEINE")[0]


def test_a_user_without_a_message_in_the_line_is_told_so() -> None:
    text = _text(queue_view(ENGLISH, _snapshot(pending=5, throughput=1.0, eta_seconds=5.0), [], messages=1, servers=5))

    assert f"### YOUR MESSAGES\n{ARROW2} You have no message in the queue right now." in text


def _own_section(view: Any) -> str:
    return _sections(view)[1][1].children[0].content


def test_every_message_of_the_user_has_a_line_and_a_long_one_is_shortened() -> None:
    own = [OwnMessage("my   long `message` " * 5, 2, 10, 40), OwnMessage("short", 7, 1, 40)]

    text = _text(queue_view(ENGLISH, _snapshot(pending=5, throughput=1.0, eta_seconds=5.0), own, messages=9, servers=40))

    assert "is at position `2` in the queue and has been delivered to `10` of `40` servers so far." in text
    assert "Your message `short` is at position `7`" in text
    assert "…" in text
    assert "`message`" not in text  # (a backtick cannot end the code the message is shown in)


def test_a_blank_line_follows_every_message_but_the_last() -> None:
    own = [OwnMessage("one", 1, 0, 3), OwnMessage("two", 2, 0, 3), OwnMessage("three", 3, 0, 3)]

    section = _own_section(queue_view(GERMAN, _snapshot(pending=5), own, messages=3, servers=3))

    lines = section.split("\n")
    assert lines[0] == "### DEINE NACHRICHTEN"
    assert [line.startswith(ARROW2) if line else None for line in lines[1:]] == [True, None, True, None, True]
    assert not section.endswith("\n")


@pytest.mark.parametrize(
    ("count", "german", "english"),
    [
        (0, "### DEINE NACHRICHTEN", "### YOUR MESSAGES"),
        (1, "### DEINE NACHRICHT", "### YOUR MESSAGE"),
        (2, "### DEINE NACHRICHTEN", "### YOUR MESSAGES"),
    ],
)
def test_the_heading_says_message_for_one_and_messages_for_none_or_more(count: int, german: str, english: str) -> None:
    own = [OwnMessage(f"m{number}", number, 0, 3) for number in range(1, count + 1)]

    assert _own_section(queue_view(GERMAN, _snapshot(pending=5), own, messages=count, servers=3)).startswith(german + "\n")
    assert _own_section(queue_view(ENGLISH, _snapshot(pending=5), own, messages=count, servers=3)).startswith(english + "\n")


def test_a_message_for_a_single_server_says_server_not_servers() -> None:
    own = [OwnMessage("hi", 1, 0, 1)]

    german = _own_section(queue_view(GERMAN, _snapshot(pending=1), own, messages=1, servers=1))
    english = _own_section(queue_view(ENGLISH, _snapshot(pending=1), own, messages=1, servers=1))

    assert german.endswith("bisher an `0` von `1` Server zugestellt.")
    assert english.endswith("delivered to `0` of `1` server so far.")


def test_the_time_is_given_in_minutes_once_it_is_a_minute_or_more() -> None:
    quiet = _snapshot(pending=5, throughput=1.0, eta_seconds=59.0)
    slow = _snapshot(pending=5, throughput=1.0, eta_seconds=90.0)

    assert f"{ARROW1}Noch etwa `59` Sekunden, bis" in _text(queue_view(GERMAN, quiet, [], messages=1, servers=3))
    assert f"{ARROW1}Noch etwa `2` Minuten, bis" in _text(queue_view(GERMAN, slow, [], messages=1, servers=3))
    assert "About `2` minutes left" in _text(queue_view(ENGLISH, slow, [], messages=1, servers=3))


def test_not_more_than_five_messages_are_listed_the_oldest_ones() -> None:
    assert QUEUE_OWN_MESSAGES_SHOWN == 5
    own = [OwnMessage(f"m{number}", number, 0, 3) for number in range(1, 9)]

    text = _text(queue_view(ENGLISH, _snapshot(pending=5, throughput=1.0, eta_seconds=5.0), own, messages=20, servers=3))

    assert text.count("Your message") == 5
    assert "`m5`" in text
    assert "`m6`" not in text
    assert "### YOUR MESSAGES" in text  # (the heading counts the messages there are, not the ones that are listed)


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_every_text_of_the_queue_exists(language: SupportedLanguage) -> None:
    busy = _text(
        queue_view(
            language,
            _snapshot(pending=5, throughput=1.0, eta_seconds=5.0),
            [OwnMessage("a", 1, 0, 1)],
            messages=2,
            servers=3,
        )
    )
    quiet = _text(queue_view(language, _snapshot(), [], messages=0, servers=3))

    assert all("global_chat." not in text and "{" not in text for text in (busy, quiet))


def test_a_message_is_shortened_to_a_few_words() -> None:
    assert shorten_text("  a   b ") == "a b"
    assert shorten_text("") == "…"
    assert len(shorten_text("x" * 100)) == 40


#
#                                       COMMANDS
#


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    runtime.store = MagicMock()
    runtime.store.message_by_copy = AsyncMock(return_value=CopyLookup(LookupStatus.UNKNOWN))  # no copy has that ID
    runtime.store.copy_ids = AsyncMock(return_value={})
    runtime.actions = MagicMock()
    return runtime


def _interaction(user_id: int = 5) -> MagicMock:
    interaction = MagicMock()
    interaction.user = SimpleNamespace(id=user_id)
    interaction.guild_id = 77
    interaction.response.send_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _cog() -> GlobalChatCommands:
    return GlobalChatCommands(MagicMock())


@pytest.mark.parametrize(
    ("age", "german", "english"),
    [
        (timedelta(seconds=30), "Gerade eben", "Just now"),
        (timedelta(seconds=-5), "Gerade eben", "Just now"),
        (timedelta(minutes=1), "Vor 1 Minute", "1 minute ago"),
        (timedelta(minutes=12), "Vor 12 Minuten", "12 minutes ago"),
        (timedelta(minutes=59, seconds=59), "Vor 59 Minuten", "59 minutes ago"),
        (timedelta(hours=1), "Vor 1 Stunde", "1 hour ago"),
        (timedelta(hours=3, minutes=5), "Vor 3 Stunden", "3 hours ago"),
        (timedelta(hours=23, minutes=59), "Vor 23 Stunden", "23 hours ago"),
        (timedelta(hours=24), "21.12.2026 13:00", "21.12.2026 13:00"),  # 12:00 UTC is 13:00 in Berlin
        (timedelta(days=5, hours=2), "17.12.2026 11:00", "17.12.2026 11:00"),
    ],
)
def test_the_time_of_a_message_is_relative_for_a_day_and_the_date_with_the_time_after_that(
    age: timedelta, german: str, english: str
) -> None:
    now = datetime(2026, 12, 22, 12, 0)

    assert when_text(GERMAN, now - age, now) == german
    assert when_text(ENGLISH, now - age, now) == english


def test_the_date_is_in_the_local_time_of_the_summer_too() -> None:
    assert when_text(GERMAN, datetime(2026, 7, 1, 12, 0), datetime(2026, 9, 1)) == "01.07.2026 14:00"


@pytest.mark.parametrize(
    ("result", "action", "expected"),
    [
        (ActionResult(ActionStatus.DONE), "edit", translate(ENGLISH, "global_chat.actions.edit.success")),
        (ActionResult(ActionStatus.DONE), "delete", translate(ENGLISH, "global_chat.actions.delete.success")),
        (ActionResult(ActionStatus.NOT_YOURS), "edit", translate(ENGLISH, "global_chat.actions.not_yours")),
        (ActionResult(ActionStatus.PENDING), "edit", translate(ENGLISH, "global_chat.actions.pending")),
        (
            ActionResult(ActionStatus.TOO_OLD),
            "edit",
            translate(ENGLISH, "global_chat.actions.too_old", minutes=EDIT_WINDOW_SECONDS // 60),
        ),
        (
            ActionResult(ActionStatus.NOT_FOUND),
            "edit",
            translate(ENGLISH, "global_chat.actions.not_found", days=RETENTION_DAYS),
        ),
    ],
)
def test_every_result_of_an_action_has_a_text(result: ActionResult, action: str, expected: str) -> None:
    assert action_text(ENGLISH, result, action) == expected


def test_a_rejected_edit_says_why() -> None:
    empty = action_text(ENGLISH, ActionResult(ActionStatus.REJECTED, Verdict("empty")))
    other = action_text(GERMAN, ActionResult(ActionStatus.REJECTED, Verdict("busy")))
    nothing = action_text(ENGLISH, ActionResult(ActionStatus.REJECTED))
    long = action_text(GERMAN, ActionResult(ActionStatus.REJECTED, Verdict("too_long", {"limit": 1000})))

    assert translate(ENGLISH, "global_chat.actions.reason.empty") in empty
    assert translate(GERMAN, "global_chat.actions.reason.default") in other
    assert translate(ENGLISH, "global_chat.actions.reason.default") in nothing
    assert "höchstens 1000 Zeichen" in long


# noinspection PyUnresolvedReferences
async def test_the_queue_command_shows_the_state_and_the_users_own_messages(runtime: Any) -> None:
    connect(runtime, 1, 10)
    connect(runtime, 2, 20)
    runtime.pipeline.pending_by_author = {5: {200, 201, 202}}
    runtime.queue.snapshot.return_value = _snapshot(pending=14, throughput=2.0, eta_seconds=7.0)
    runtime.queue.pending_messages = 4
    runtime.queue.progress_of.side_effect = lambda message_id: {200: (3, 10), 201: None}.get(message_id)
    runtime.queue.position_of.side_effect = lambda message_id: {200: 3, 201: None}.get(message_id)
    runtime.store.message = AsyncMock(
        side_effect=lambda message_id: _record(message_id, content=f"m{message_id}") if message_id != 202 else None
    )
    interaction = _interaction()

    await GlobalChatCommands.show_queue.callback(_cog(), interaction)  # type: ignore[call-arg, arg-type]

    kwargs = last_await(interaction.response.send_message).kwargs
    assert kwargs["ephemeral"] is True
    text = _text(kwargs["view"])
    assert "Es warten `4` Nachrichten darauf, auf `2` Servern zugestellt zu werden." in text  # messages, and the servers
    assert "Deine Nachricht `m200` befindet sich an der `3.` Position" in text
    assert "von `10` Servern" in text and "an `7`" in text  # 7 of 10 done
    assert "m201" not in text


def _command_text(language: SupportedLanguage, key: str) -> str:
    text = lookup(language, f"commands.global_chat.message.{key}")
    assert text is not None
    return text


def test_one_command_manages_the_own_messages_with_a_required_choice_of_what_to_do() -> None:
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.manage_message))

    assert command.parent is GlobalChatCommands.global_chat
    assert (command.name, command.description) == (_command_text(ENGLISH, "name"), _command_text(ENGLISH, "description"))
    action, message = command.parameters
    assert (action.name, action.display_name, action.required) == ("action", ACTION_PARAMETER, True)
    assert (message.name, message.required) == ("message", True)
    assert [(choice.name, choice.value) for choice in action.choices] == [
        (_command_text(ENGLISH, "choices.edit"), "edit"),
        (_command_text(ENGLISH, "choices.delete"), "delete"),
    ]
    assert _command_text(GERMAN, "name") == "nachricht"


def test_the_choices_and_the_description_of_the_command_have_the_same_emoji_in_every_language() -> None:
    for key in ("choices.edit", "choices.delete"):
        german, english = _command_text(GERMAN, key), _command_text(ENGLISH, key)
        assert german.split(" - ")[0] == english.split(" - ")[0]
        assert len(german) <= 100 and len(english) <= 100  # what Discord allows for the name of a choice
    assert _command_text(GERMAN, "description").rsplit(" ", 1)[1] == _command_text(ENGLISH, "description").rsplit(" ", 1)[1]


def test_the_context_menu_of_a_message_has_an_entry_to_edit_and_one_to_delete_for_servers_only() -> None:
    edit, delete = _cog().message_menus

    assert [menu.type for menu in (edit, delete)] == [AppCommandType.message] * 2
    assert len((edit, delete)) <= MAX_CONTEXT_MENU_MESSAGE_COMMANDS  # (the rest of the bot shares the limit)
    assert (edit.name, delete.name) == (_menu_text(ENGLISH, "edit"), _menu_text(ENGLISH, "delete"))
    for menu in (edit, delete):
        assert (menu.allowed_contexts.guild, menu.allowed_contexts.dm_channel, menu.allowed_contexts.private_channel) == (  # type: ignore[union-attr]
            True,
            False,
            False,
        )
        assert (menu.allowed_installs.guild, menu.allowed_installs.user) == (True, False)  # type: ignore[union-attr]
        for language in (GERMAN, ENGLISH):  # what Discord allows for the name of a context menu entry
            assert 1 <= len(_menu_text(language, "edit" if menu is edit else "delete")) <= MAX_CONTEXT_MENU_NAME


def _menu_text(language: SupportedLanguage, key: str) -> str:
    text = lookup(language, f"commands.global_chat.context_menu.message.{key}.name")
    assert text is not None
    return text


async def test_the_context_menu_entries_are_added_to_the_command_tree_and_taken_out_again() -> None:
    client = MagicMock()
    cog = GlobalChatCommands(client)

    await cog.cog_load()
    await cog.cog_unload()

    assert [call.args for call in client.tree.add_command.call_args_list] == [(menu,) for menu in cog.message_menus]
    assert [(call.args, call.kwargs) for call in client.tree.remove_command.call_args_list] == [
        ((menu.name,), {"type": AppCommandType.message}) for menu in cog.message_menus
    ]


async def test_the_context_menu_of_a_copy_edits_or_deletes_the_message_behind_it(runtime: Any) -> None:
    copy = SimpleNamespace(id=1500000000000000001)  # the message the entry was used on: a copy on this server
    record = _record(100, content="mine")
    runtime.store.message_by_copy = AsyncMock(return_value=CopyLookup(LookupStatus.FOUND, record))
    runtime.store.message = AsyncMock(return_value=record)
    runtime.actions.delete_own = AsyncMock(return_value=ActionResult(ActionStatus.DONE))
    editing, deleting = _interaction(), _interaction()
    cog = _cog()

    await cog.edit_from_menu(editing, copy)  # type: ignore[arg-type]
    await cog.delete_from_menu(deleting, copy)  # type: ignore[arg-type]

    runtime.store.message_by_copy.assert_awaited_with(77, copy.id)
    modal = last_await(editing.response.send_modal).args[0]
    assert (modal.message_id, modal.text_input.default) == (100, "mine")
    runtime.actions.delete_own.assert_awaited_once_with(5, 100)
    assert last_await(deleting.followup.send).args[0] == translate(GERMAN, "global_chat.actions.delete.success")


async def test_the_context_menu_of_a_message_that_is_no_copy_says_it_was_not_found(runtime: Any) -> None:
    runtime.store.message = AsyncMock(return_value=None)
    runtime.actions.delete_own = AsyncMock()
    editing, deleting = _interaction(), _interaction()
    stranger = SimpleNamespace(id=1500000000000000009)
    cog = _cog()

    await cog.edit_from_menu(editing, stranger)  # type: ignore[arg-type]
    await cog.delete_from_menu(deleting, stranger)  # type: ignore[arg-type]

    not_found = translate(GERMAN, "global_chat.actions.not_found", days=RETENTION_DAYS)
    assert last_await(editing.response.send_message).args[0] == not_found
    assert last_await(deleting.followup.send).args[0] == not_found
    runtime.actions.delete_own.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_the_message_command_opens_a_form_with_the_text_of_the_message_to_edit(runtime: Any) -> None:
    record = _record(100, content="my text")
    runtime.store.message = AsyncMock(return_value=record)
    interaction = _interaction()

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "edit", "100")  # type: ignore[call-arg, arg-type]

    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, EditMessageModal)
    assert (modal.message_id, modal.text_input.default, modal.text_input.required) == (100, "my text", True)
    assert modal.text_input.max_length == MESSAGE_MAX_LENGTH  # the form takes no more than a message may have
    assert modal.text_input.to_component_dict()["label"] == translate(GERMAN, "global_chat.actions.edit.label")
    for language in (GERMAN, ENGLISH):  # what Discord allows for the label of a field of a form
        assert len(translate(language, "global_chat.actions.edit.label")) <= MAX_MODAL_TEXTINPUT_LABEL


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("message", "record", "expected"),
    [
        ("abc", None, ActionStatus.NOT_FOUND),
        ("100", None, ActionStatus.NOT_FOUND),
        ("100", _record(100, author_id=6), ActionStatus.NOT_YOURS),
        ("100", _record(100, age=timedelta(seconds=EDIT_WINDOW_SECONDS + 5)), ActionStatus.TOO_OLD),
        ("100", _record(100, status=MessageStatus.PENDING), ActionStatus.PENDING),  # not on all servers yet
    ],
)
async def test_the_message_command_tells_why_a_message_cannot_be_edited(
    runtime: Any, message: str, record: Any, expected: ActionStatus
) -> None:
    runtime.store.message = AsyncMock(return_value=record)
    interaction = _interaction()

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "edit", message)  # type: ignore[call-arg, arg-type]

    assert last_await(interaction.response.send_message).args[0] == action_text(GERMAN, ActionResult(expected))
    interaction.response.send_modal.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_message_with_media_can_be_edited_down_to_nothing(runtime: Any) -> None:
    record = _record(100, content="", attachments=[{"kind": "file"}])
    runtime.store.message = AsyncMock(return_value=record)
    interaction = _interaction()

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "edit", "100")  # type: ignore[call-arg, arg-type]

    modal = last_await(interaction.response.send_modal).args[0]
    assert (modal.text_input.required, modal.text_input.default) == (False, None)


async def test_submitting_the_form_edits_the_message_and_tells_the_user(runtime: Any) -> None:
    runtime.actions.edit_own = AsyncMock(return_value=ActionResult(ActionStatus.DONE))
    modal = EditMessageModal(ENGLISH, _record(100))
    modal.text_input._value = "changed"
    interaction = _interaction()

    await modal.on_submit(interaction)

    runtime.actions.edit_own.assert_awaited_once_with(5, 100, "changed")
    assert last_await(interaction.followup.send).args[0] == translate(ENGLISH, "global_chat.actions.edit.success")


# noinspection PyUnresolvedReferences
async def test_the_message_command_deletes_the_message_and_says_so(runtime: Any) -> None:
    runtime.actions.delete_own = AsyncMock(
        side_effect=[ActionResult(ActionStatus.DONE), ActionResult(ActionStatus.NOT_YOURS)]
    )
    runtime.store.message = AsyncMock(side_effect=lambda message_id: _record(message_id))
    interaction = _interaction()

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "delete", "100")  # type: ignore[call-arg, arg-type]
    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "delete", "101")  # type: ignore[call-arg, arg-type]
    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "delete", "nope")  # type: ignore[call-arg, arg-type]

    first, second, third = (call.args[0] for call in interaction.followup.send.await_args_list)
    assert first == translate(GERMAN, "global_chat.actions.delete.success")
    assert second == translate(GERMAN, "global_chat.actions.not_yours")
    assert third == translate(GERMAN, "global_chat.actions.not_found", days=RETENTION_DAYS)
    assert [call.args for call in runtime.actions.delete_own.await_args_list] == [(5, 100), (5, 101)]


# noinspection PyUnresolvedReferences
async def test_a_message_is_also_found_by_the_id_it_has_on_the_server_of_the_user(runtime: Any) -> None:
    copy_id = 1500000000000000001  # what "Copy Message ID" gives the user on their server
    runtime.store.message_by_copy = AsyncMock(return_value=CopyLookup(LookupStatus.FOUND, _record(100, content="mine")))
    runtime.store.message = AsyncMock(return_value=_record(100, content="mine"))  # as it is by now
    runtime.actions.delete_own = AsyncMock(return_value=ActionResult(ActionStatus.DONE))
    interaction = _interaction()

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "delete", f" {copy_id} ")  # type: ignore[call-arg, arg-type]
    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "edit", str(copy_id))  # type: ignore[call-arg, arg-type]

    runtime.store.message_by_copy.assert_awaited_with(77, copy_id)  # the server the command was used on
    runtime.store.message.assert_awaited_with(100)
    runtime.actions.delete_own.assert_awaited_once_with(5, 100)  # ... but the message itself is deleted by its own ID
    modal = last_await(interaction.response.send_modal).args[0]
    assert (modal.message_id, modal.text_input.default) == (100, "mine")


@pytest.mark.parametrize("text", ["", "  ", "-5", "1.5", "9" * 25, str(2**63)])
async def test_a_text_that_is_no_id_of_anything_is_not_found_without_asking_the_database(runtime: Any, text: str) -> None:
    runtime.store.message = AsyncMock()

    assert await find_message(77, text) is None

    runtime.store.message_by_copy.assert_not_awaited()
    runtime.store.message.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_link_to_a_copy_finds_the_message_on_whichever_server_the_link_is_from(runtime: Any) -> None:
    runtime.store.message_by_copy = AsyncMock(return_value=CopyLookup(LookupStatus.FOUND, _record(100)))
    runtime.store.message = AsyncMock(return_value=_record(100))
    runtime.actions.delete_own = AsyncMock(return_value=ActionResult(ActionStatus.DONE))
    interaction = _interaction()
    link = "https://discord.com/channels/88/99/1500000000000000001"

    await GlobalChatCommands.manage_message.callback(_cog(), interaction, "delete", f"  {link}\n")  # type: ignore[call-arg, arg-type]

    runtime.store.message_by_copy.assert_awaited_once_with(88, 1500000000000000001)  # the server in the link, not 77
    runtime.actions.delete_own.assert_awaited_once_with(5, 100)
    assert last_await(interaction.followup.send).args[0] == translate(GERMAN, "global_chat.actions.delete.success")


async def test_a_link_to_something_else_or_with_numbers_too_big_is_not_found(runtime: Any) -> None:
    runtime.store.message = AsyncMock()

    assert await find_message(77, "https://discord.com/channels/88/99/1500000000000000001") is None  # no copy of ours
    runtime.store.message_by_copy.assert_awaited_once_with(88, 1500000000000000001)

    assert await find_message(77, f"https://discord.com/channels/88/99/{2**63}") is None
    assert await find_message(77, f"https://discord.com/channels/{2**63}/99/5") is None
    assert runtime.store.message_by_copy.await_count == 1  # the database was not asked about numbers like these
    runtime.store.message.assert_not_awaited()  # and a link never means the internal ID


async def test_the_id_of_the_message_itself_is_found_without_a_server_too(runtime: Any) -> None:
    runtime.store.message = AsyncMock(return_value=_record(100))

    found = await find_message(None, "100")

    assert found is not None and found.id == 100

    runtime.store.message_by_copy.assert_not_awaited()


async def test_the_autocomplete_offers_the_messages_with_their_age_and_id_filtered_by_what_was_typed(
    runtime: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 22, 12, 0)
    patch_commands(monkeypatch, "utc_now", lambda: now)
    runtime.actions.choices = AsyncMock(
        return_value=[
            replace(_record(1, content="hello   world"), created_at=now - timedelta(minutes=5)),
            replace(_record(2, content=""), created_at=now - timedelta(hours=2)),
            replace(_record(123456789012345, content="x" * 300), created_at=now - timedelta(days=1)),
            replace(_record(4, content="on its way", status=MessageStatus.PENDING), created_at=now - timedelta(seconds=9)),
        ]
    )
    # these have a copy on this server - the ID of the copy is shown, not the one of the message
    runtime.store.copy_ids = AsyncMock(
        return_value={1: 1500000000000000001, 123456789012345: 1500000000000000003, 4: 1500000000000000004}
    )
    interaction = _interaction()

    cog: Any = _cog()
    interaction.namespace = SimpleNamespace(action="delete", message="")  # what was typed so far
    everything = await cog.message_choices(interaction, "")
    interaction.namespace = SimpleNamespace(action="edit", message="WORLD")
    filtered = await cog.message_choices(interaction, "WORLD")
    interaction.namespace = SimpleNamespace(message="")  # no action chosen yet: everything that can be deleted
    undecided = await cog.message_choices(interaction, "")

    no_text = translate(GERMAN, "global_chat.actions.no_text")
    assert [(choice.value, choice.name) for choice in everything[:2]] == [
        ("1", "hello world (Vor 5 Minuten - ID: 1500000000000000001)"),
        ("2", f"{no_text} (Vor 2 Stunden - ID: 2)"),  # no copy here (yet): the ID of the message itself
    ]
    # a long text gives way - the date and the ID stay, and the name fits what Discord allows
    assert everything[2].name.endswith("… (21.12.2026 13:00 - ID: 1500000000000000003)")
    assert len(everything[2].name) == 100
    # a message that is not on all servers yet has no ID to copy: it says so, even if this server has its copy already
    assert (everything[3].value, everything[3].name) == ("4", "on its way (Gerade eben - Wird gesendet..)")
    assert [choice.value for choice in filtered] == ["1"]
    assert len(undecided) == 4
    runtime.store.copy_ids.assert_awaited_with(77, [1, 2, 123456789012345, 4])
    pasted = await cog.message_choices(interaction, " 1500000000000000003 ")  # an ID copied on the server finds its message
    assert [(choice.value, "ID: 1500000000000000003" in choice.name) for choice in pasted] == [("123456789012345", True)]
    linked = await cog.message_choices(interaction, "https://discord.com/channels/77/99/1500000000000000003")
    assert [choice.value for choice in linked] == ["123456789012345"]  # a pasted message link finds it by the ID in it
    assert [call.kwargs for call in runtime.actions.choices.await_args_list] == [
        {"editable_only": False},
        {"editable_only": True},
        {"editable_only": False},
        {"editable_only": False},
        {"editable_only": False},
    ]


async def test_an_edit_shows_the_previews_of_the_links_of_the_new_text(harness: Harness) -> None:
    harness.add(_record(), (1, 900, SENT))
    card = LinkCard("https://example.com/p", "Title")
    card_builder = AsyncMock(return_value=(("https://cdn.example/a.png",), (card,)))
    harness.actions.card_builder = card_builder

    await harness.actions.edit_own(5, 100, "see https://example.com/p")

    card_builder.assert_awaited_once_with("see https://example.com/p", 5)
    kwargs = last_await(harness.rebuilder.chat).kwargs
    assert (kwargs["extra_media"], kwargs["cards"]) == (("https://cdn.example/a.png",), (card,))


@pytest.mark.parametrize(
    ("sent_as", "fallback"),
    [(MessageDesign.CUSTOM_EMBED, MessageDesign.CLASSIC), (MessageDesign.CUSTOM_CONTAINER, MessageDesign.CONTAINER)],
)
async def test_an_edit_of_a_copy_in_an_own_design_uses_its_template_and_keeps_its_kind_of_message(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, sent_as: MessageDesign, fallback: MessageDesign
) -> None:
    template = CustomTemplate.of(PayloadKind.EMBED, "{message}", [])
    harness.runtime.registry.set_custom_design(1, harness.runtime.registry.get(1).language, template)
    drawn: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        actions_module,
        "render_message",
        lambda design, _, __, shown, **kwargs: drawn.append((design, shown, kwargs["fallback"])),
    )
    harness.add(_record(), (1, 900, SENT))
    harness.copies = [replace(harness.copies[0], design=sent_as)]

    await harness.actions.edit_own(5, 100, "new")
    await settle()

    assert drawn == [(sent_as, template, fallback)]
