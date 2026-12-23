import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException, NotFound
from discord.ui import LayoutView, MediaGallery, TextDisplay

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import DeliveryStatus, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.jobs import BatchResult, JobOutcome
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.container import render_container
from features.global_chat.message_flow import mentions as mentions_module
from features.global_chat.message_flow.mentions import MentionNotifier
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, Mention
from tests.global_chat.queue_support import ManualClock, last_await, pinged, settle
from tests.global_chat.runtime_support import NOW, connect
from tests.shared_support import reread

GERMAN = SupportedLanguage.GERMAN


def _http(kind: type[HTTPException]) -> HTTPException:
    return kind(SimpleNamespace(status=403, reason="x"), "x")


def _record(origin_guild_id: int | None = 1) -> MessageRecord:
    return MessageRecord(
        100, MessageType.USER, 5, origin_guild_id, 10, 777, "hi <@6>", None, None, MessageStatus.DISTRIBUTED, NOW
    )


class Notifying:
    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock = ManualClock()
        self.registry = GuildRegistry()
        connect(SimpleNamespace(registry=self.registry), 1, 10, language=GERMAN)
        self.user = MagicMock()
        self.user.send = AsyncMock()
        self.client = MagicMock()
        self.client.get_user.side_effect = lambda user_id: self.user if user_id == 6 else None
        self.client.fetch_user = AsyncMock(return_value=None)
        self.store = MagicMock()
        self.notifier = MentionNotifier(self.client, self.registry, self.store, clock=self.clock)
        monkeypatch.setattr(mentions_module, "get_user_language", AsyncMock(return_value=GERMAN))
        self.record = _record()
        self.store.message = AsyncMock(return_value=self.record)  # (it is still there)
        self.chat = ChatMessage(
            100, ChatAuthor(5, "Alice", None), "hello @Bob", ServerStats(2, "Other Server", None, 5, None, None), None, ()
        )
        self.result = BatchResult(100, {1: JobOutcome(DeliveryStatus.SENT, 4242)}, 0.1, 0.2)

    def schedule(self, *mentioned: Mention, **changes: Any) -> None:
        self.notifier.schedule(
            changes.get("chat", self.chat), changes.get("record", self.record), mentioned or (Mention(6, True),), self.result
        )

    # noinspection PyProtectedMember
    @property
    def waiting(self) -> int:
        return self.notifier._notices.qsize()


@pytest.fixture
def notifying(monkeypatch: pytest.MonkeyPatch) -> Notifying:
    return Notifying(monkeypatch)


def test_a_mentioned_user_is_told_once_in_a_while(notifying: Notifying) -> None:
    notifying.schedule()
    assert notifying.waiting == 1

    notifying.schedule()  # mentioned again right after: no second DM
    assert notifying.waiting == 1

    notifying.clock.advance(31)
    notifying.schedule()
    assert reread(notifying).waiting == 2


def test_every_mentioned_user_is_told_and_nobody_is_told_about_their_own_message(notifying: Notifying) -> None:
    notifying.schedule(Mention(6, True), Mention(7, False), Mention(5, True))  # (5 is the author)

    assert [notice.recipient_id for notice in _drain(notifying)] == [6, 7]


# noinspection PyProtectedMember
def _drain(notifying: Notifying) -> list[Any]:
    return [notifying.notifier._notices.get_nowait() for _ in range(notifying.waiting)]


def test_a_user_who_turned_it_off_or_is_banned_is_not_told(notifying: Notifying) -> None:
    notifying.notifier.filters.append(lambda recipient, author: recipient != 6)

    notifying.schedule()

    assert notifying.waiting == 0
    notifying.notifier.filters[:] = [lambda recipient, author: True]
    notifying.schedule()
    assert notifying.waiting == 1


def test_more_notifications_than_fit_are_dropped(notifying: Notifying, caplog: pytest.LogCaptureFixture) -> None:
    notifying.notifier._notices = asyncio.Queue(maxsize=1)
    notifying.schedule()

    with caplog.at_level(logging.INFO, logger="discord"):
        notifying.clock.advance(31)
        notifying.schedule()

    assert notifying.waiting == 1
    assert "Dropped a mention notification" in caplog.text


def test_the_link_leads_to_the_message_on_the_server_it_was_written_on_only_for_a_member_of_it(notifying: Notifying) -> None:
    notifying.schedule(Mention(6, True), Mention(7, False))

    member, stranger = _drain(notifying)
    assert member.jump_url == "https://discord.com/channels/1/10/4242"
    assert stranger.jump_url is None  # (the link would lead nowhere for somebody who is not on that server)


def test_the_link_of_a_chat_in_a_thread_leads_into_the_thread(notifying: Notifying) -> None:
    connect(SimpleNamespace(registry=notifying.registry), 1, 55, language=GERMAN, parent=10)  # (the chat is thread 55 of 10)

    assert notifying.notifier._jump_url(notifying.record, notifying.result) == "https://discord.com/channels/1/55/4242"


def test_there_is_no_link_without_a_copy_a_server_or_an_origin(notifying: Notifying) -> None:
    jump = notifying.notifier._jump_url

    assert jump(_record(origin_guild_id=None), notifying.result) is None
    assert jump(_record(origin_guild_id=9), notifying.result) is None  # not connected any more
    assert jump(notifying.record, BatchResult(100, {1: JobOutcome(DeliveryStatus.FAILED)}, None, None)) is None
    assert jump(notifying.record, BatchResult(100, {}, None, None)) is None


def _heading(view: LayoutView) -> str:
    """The line of the DM above the copy of the message."""
    first = view.children[0]
    assert isinstance(first, TextDisplay)
    return first.content


def _texts(view: LayoutView) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def _media(view: LayoutView) -> list[str]:
    galleries = (child for child in view.walk_children() if isinstance(child, MediaGallery))
    return [item.media.url for gallery in galleries for item in gallery.items]


async def test_the_dm_says_who_and_where_has_the_link_and_a_full_copy_of_the_message_in_the_language_of_the_user(
    notifying: Notifying,
) -> None:
    chat = ChatMessage(
        100,
        ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01"),
        "hey @Bob",
        ServerStats(2, "Other Server", None, 5, 1, None),
        "https://discord.gg/abc",
        (OutgoingFile("a.png", b"data"),),
        ("https://tenor/b.gif",),
    )
    notifying.schedule(chat=chat)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    call = last_await(notifying.user.send)
    view = call.kwargs["view"]
    assert _heading(view) == (
        translate(GERMAN, "global_chat.mention_dm.message", author="Alice", server="Other Server")
        + " "
        + translate(GERMAN, "global_chat.mention_dm.jump", url="https://discord.com/channels/1/10/4242")
    )
    # the copy is what a server of this language would show
    shown = render_container(chat, GERMAN, heading=_heading(view)).view
    assert shown is not None and view.to_components() == shown.to_components()
    assert "[`👤` › Alice](https://discord.com/users/5)" in _texts(view) and "hey @Bob" in _texts(view)
    assert _media(view) == ["attachment://a.png", "https://tenor/b.gif"]
    assert "Nachricht gesendet von" in _texts(view)
    (file,) = call.kwargs["files"]
    assert file.filename == "a.png"


async def test_a_message_that_was_deleted_meanwhile_is_told_to_nobody(notifying: Notifying) -> None:
    notifying.schedule()
    notifying.store.message.return_value = replace(notifying.record, status=MessageStatus.DELETED)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    notifying.user.send.assert_not_awaited()
    notifying.store.message.assert_awaited_once_with(100)
    notifying.schedule()  # nobody was told: the next mention does not have to wait
    assert reread(notifying).waiting == 1


async def test_a_message_the_store_does_not_know_any_more_is_still_told(notifying: Notifying) -> None:
    notifying.schedule()
    notifying.store.message.return_value = None

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    notifying.user.send.assert_awaited_once()


async def test_a_spoiler_in_the_dm_is_a_spoiler_too(notifying: Notifying) -> None:
    chat = ChatMessage(
        100,
        ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01"),
        "look",
        ServerStats(2, "Other Server", None, 5, 1, None),
        "https://discord.gg/abc",
        (OutgoingFile("SPOILER_media-1.png", b"data"),),
        (),
    )
    notifying.schedule(chat=chat)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    (file,) = last_await(notifying.user.send).kwargs["files"]
    assert (file.filename, file.spoiler) == ("SPOILER_media-1.png", True)


async def test_the_names_in_the_line_of_the_dm_cannot_format_it(notifying: Notifying) -> None:
    chat = ChatMessage(
        100,
        ChatAuthor(5, "**Evil**](https://x.example)", None),
        "hi",
        ServerStats(2, "*Server*~~x~~", None, 5, None, None),
        None,
    )
    notifying.schedule(chat=chat)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    text = _heading(last_await(notifying.user.send).kwargs["view"])
    assert "**∗∗Evil∗∗)(https://x.example)**" in text and "**∗Server∗~\u200b~x~\u200b~**" in text


async def test_the_dm_of_a_message_without_server_or_link_still_makes_sense(notifying: Notifying) -> None:
    chat = ChatMessage(100, ChatAuthor(5, "Alice", None), "", None, None)
    notifying.notifier.schedule(chat, _record(origin_guild_id=None), (Mention(6, True),), notifying.result)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    call = last_await(notifying.user.send)
    heading = _heading(call.kwargs["view"])
    assert translate(GERMAN, "global_chat.mention_dm.unknown_server") in heading
    assert "discord.com/channels" not in heading
    assert _media(call.kwargs["view"]) == [] and call.kwargs["files"] == []


async def test_the_dm_pings_nobody_whatever_the_message_says(notifying: Notifying) -> None:
    chat = ChatMessage(100, ChatAuthor(5, "@everyone <@&9>", None), "@everyone @here", None, None)
    notifying.schedule(chat=chat)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())

    assert pinged(notifying.user.send) == {"parse": []}


async def test_a_user_who_is_not_cached_is_fetched_and_one_who_does_not_exist_is_skipped(notifying: Notifying) -> None:
    notifying.schedule()
    notice = notifying.notifier._notices.get_nowait()
    fetched = MagicMock()
    fetched.send = AsyncMock()
    notifying.client.get_user.side_effect = lambda user_id: None
    notifying.client.fetch_user = AsyncMock(return_value=fetched)

    await notifying.notifier._send(notice)
    fetched.send.assert_awaited_once()

    notifying.client.fetch_user = AsyncMock(side_effect=_http(NotFound))
    await notifying.notifier._send(notice)


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_closed_dms_are_no_error(notifying: Notifying, error: type[HTTPException]) -> None:
    notifying.schedule()
    notifying.user.send.side_effect = _http(error)

    await notifying.notifier._send(notifying.notifier._notices.get_nowait())


# noinspection PyUnresolvedReferences
async def test_the_worker_sends_the_notices_one_after_the_other_and_survives_a_failure(
    notifying: Notifying, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mentions_module, "MENTION_DM_PACING_SECONDS", 0)
    notifying.user.send.side_effect = [RuntimeError("a bug"), None]
    notifying.schedule()
    notifying.clock.advance(31)
    notifying.schedule()

    with caplog.at_level(logging.ERROR, logger="discord"):
        notifying.notifier.start()
        notifying.notifier.start()  # starting twice changes nothing
        await settle(30)
        await notifying.notifier.stop()
        await notifying.notifier.stop()

    assert notifying.user.send.await_count == 2
    assert "Could not send a mention notification" in caplog.text
