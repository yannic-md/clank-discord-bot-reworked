import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, Member, NotFound, StickerFormatType
from discord import MessageType as DiscordMessageType
from discord.ui import Separator

from core.db.repositories.global_chat.message_repository import DeliveryRecord, MessageRecord
from core.enums.global_chat import DeliveryStatus, GuildStatus, MessageDesign, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.ids import utc_now
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import MENTION_DM_MAX_PER_MESSAGE, MESSAGE_MAX_LENGTH
from features.global_chat.delivery.jobs import BatchResult, PermanentError
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.levels.curve import total_xp_for
from features.global_chat.levels.experience import ExperienceService, UserStats
from features.global_chat.message_flow import pipeline as pipeline_module
from features.global_chat.message_flow import store as store_module
from features.global_chat.message_flow.model import LinkCard, Mention, ReplyPreview
from features.global_chat.message_flow.pipeline import Draft, MessagePipeline
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.safety.cooldown import MessageCooldowns
from features.global_chat.safety.guards import (
    PRIORITY_COOLDOWN,
    PRIORITY_DUPLICATE,
    PRIORITY_FOREIGN,
    PRIORITY_LENGTH,
    PRIORITY_VERIFICATION,
    Verdict,
    prefix_command_guard,
)
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock, ScriptedSender, last_await, make_queue, pinged, settle
from tests.global_chat.runtime_support import NOW, connect

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


class World:
    """A Global-Chat with three servers (two English, one German) and the parts a message passes on its way. They use the
    classic design, so the embeds say what every server gets."""

    def __init__(self) -> None:
        self.clock = ManualClock()
        self.sender = ScriptedSender()
        self.queue, _ = make_queue(self.sender, self.clock, workers=8)
        self.registry = GuildRegistry()
        self.runtime_stub = SimpleNamespace(registry=self.registry)
        classic = MessageDesign.CLASSIC
        connect(self.runtime_stub, 1, 10, language=ENGLISH, design=classic)  # the server the messages are written on
        connect(self.runtime_stub, 2, 20, language=GERMAN, design=classic)
        connect(self.runtime_stub, 3, 30, language=ENGLISH, design=classic)
        self.stats = MagicMock()
        self.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, "About us")
        self.store = MessageStore()
        self.client = MagicMock()
        self.client.user = SimpleNamespace(id=4242, name="Clank")
        self.experience = ExperienceService(clock=self.clock, roll=lambda low, high: 20)
        self.pipeline = MessagePipeline(
            self.client,
            self.registry,
            self.stats,
            self.store,
            self.queue,
            experience=self.experience,
            cooldowns=MessageCooldowns(3.0, 0.0, self.clock),
            clock=self.clock,
        )
        self.queue.start()


# noinspection PyUnresolvedReferences
@pytest.fixture
async def world(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(store_module, "previous_message", AsyncMock(return_value=None))  # no database
    world = World()
    yield world
    await world.queue.stop()


async def _handle(world: World, message: Any) -> None:
    task = asyncio.create_task(world.pipeline.handle(message))
    await settle()
    await asyncio.wait_for(task, 1)


#
#                                       THE WAY OF A MESSAGE
#


async def test_a_message_is_sent_to_every_server_and_its_original_is_deleted_afterwards(world: World) -> None:
    message = make_message()
    gate = world.sender.hold_server(2)  # the copy for the German server hangs for now
    task = asyncio.create_task(world.pipeline.handle(message))
    await settle()

    assert sorted(job.guild_id for job in world.sender.delivered) == [1, 2, 3]
    message.delete.assert_not_awaited()  # not before every server has its copy
    (record,) = world.store._messages
    assert world.pipeline.pending_by_author == {5: {record.id}}

    gate.set()
    await asyncio.wait_for(task, 1)

    message.delete.assert_awaited_once()
    assert world.pipeline.pending_by_author == {}
    assert (record.author_id, record.origin_guild_id, record.origin_channel_id, record.origin_message_id) == (5, 1, 10, 777)
    assert (record.content, record.status) == ("hello world", MessageStatus.PENDING)
    assert world.store._distributed == [record.id]


@pytest.mark.parametrize("community", [False, True])
async def test_a_server_that_did_not_choose_gives_its_invite_only_as_a_community_server(
    world: World, community: bool
) -> None:
    connect(world, 1, 10, design=MessageDesign.CLASSIC, invite_public=None)
    world.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, None, community=community)

    await _handle(world, make_message(content="hello"))

    by_guild = {job.guild_id: job.payload for job in world.sender.delivered}
    assert ("Join Server" in by_guild[1].embeds[0].fields[0].value) is community


async def test_the_message_is_rendered_once_per_language_and_never_pings(world: World) -> None:
    await _handle(world, make_message(content="hi @everyone"))

    by_guild = {job.guild_id: job.payload for job in world.sender.delivered}
    assert by_guild[1] is by_guild[3]  # the same payload for the two English servers
    assert by_guild[1] is not by_guild[2]
    (embed,) = by_guild[1].embeds
    assert (by_guild[1].username, by_guild[1].avatar_url) == (None, None)  # the webhook keeps its own name and picture
    assert embed.title == "`👤` › Alice"
    assert embed.footer.text == "Home (👥100 - 🤖2)\n› About us"
    assert "everyone" in embed.description  # the text is there, without the ping
    assert "@everyone" not in embed.description
    assert embed.fields[0].value.startswith("[`📍` Join Server](https://discord.gg/abc)")  # the invite of the server
    assert by_guild[2].embeds[0].fields[0].value.endswith("\n-# › Nachricht gesendet von `alice`")  # right below the links


async def test_a_message_from_a_bot_a_webhook_a_dm_or_a_system_event_is_ignored(world: World) -> None:
    for message in (
        make_message(bot=True),
        make_message(webhook_id=9),
        make_message(guild=False),
        make_message(message_type=DiscordMessageType.pins_add),
    ):
        await _handle(world, message)
        message.delete.assert_not_awaited()

    assert world.sender.delivered == []


async def test_a_reply_is_a_message_too(world: World) -> None:
    await _handle(world, make_message(message_type=DiscordMessageType.reply))

    assert len(world.sender.delivered) == 3


@pytest.mark.parametrize("status", [GuildStatus.CLOSED, GuildStatus.BROKEN])
async def test_a_channel_of_a_chat_that_is_closed_or_broken_is_left_alone(world: World, status: GuildStatus) -> None:
    world.registry.set_status(1, status)
    message = make_message()

    await _handle(world, message)

    assert world.sender.delivered == []
    message.delete.assert_not_awaited()
    message.channel.send.assert_not_awaited()


async def test_a_message_in_any_other_channel_is_ignored(world: World) -> None:
    message = make_message(channel_id=999)

    await _handle(world, message)

    assert world.sender.delivered == []
    message.delete.assert_not_awaited()


async def test_the_hooks_after_the_distribution_run_even_if_one_of_them_fails(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[tuple[MessageRecord, BatchResult]] = []

    async def asynchronous(record: MessageRecord, result: BatchResult) -> None:
        calls.append((record, result))

    def synchronous(record: MessageRecord, result: BatchResult) -> None:
        calls.append((record, result))

    def broken(_record: MessageRecord, _result: BatchResult) -> None:
        raise RuntimeError("a bug")

    world.pipeline.after_distribution.extend([broken, asynchronous, synchronous])

    with caplog.at_level(logging.ERROR, logger="discord"):
        await _handle(world, make_message())

    assert len(calls) == 2
    assert {len(result.outcomes) for _, result in calls} == {3}
    assert "hook failed" in caplog.text


def _user(user_id: int, *, bot: bool = False, member: bool = False) -> Any:
    user = MagicMock(spec=Member) if member else SimpleNamespace()
    user.id, user.bot = user_id, bot
    return user


async def test_the_users_a_message_mentions_are_told_after_it_was_passed_on(world: World) -> None:
    calls: list[Any] = []
    world.pipeline.mention_hook = lambda *arguments: calls.append(arguments)
    friend = _user(6, member=True)
    users = [friend, _user(7), _user(8, bot=True), _user(5), friend, *(_user(100 + n) for n in range(5))]

    await _handle(world, make_message(mentions=users))

    ((chat, record, mentioned, result),) = calls
    assert (chat.message_id, record.id, len(result.outcomes)) == (record.id, record.id, 3)
    # (no bot, not the author, nobody twice, and no more than a message may tell)
    assert mentioned == (Mention(6, True), Mention(7, False), Mention(100, False))
    assert len(mentioned) == MENTION_DM_MAX_PER_MESSAGE


async def test_a_message_that_mentions_nobody_tells_nobody(world: World) -> None:
    calls: list[Any] = []
    world.pipeline.mention_hook = lambda *arguments: calls.append(arguments)

    await _handle(world, make_message(mentions=[_user(8, bot=True), _user(5)]))
    await _handle(world, make_message(message_id=2))

    assert calls == []


async def test_a_notification_that_fails_does_not_stop_the_message(world: World, caplog: pytest.LogCaptureFixture) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("a bug")

    world.pipeline.mention_hook = broken
    message = make_message(mentions=[_user(6)])

    with caplog.at_level(logging.ERROR, logger="discord"):
        await _handle(world, message)

    assert "mention notification failed" in caplog.text
    message.delete.assert_awaited_once()


async def test_a_delete_that_fails_does_not_matter(world: World) -> None:
    for error in (NotFound, Forbidden):
        message = make_message()
        message.delete.side_effect = error(SimpleNamespace(status=404, reason="x"), "gone")

        await _handle(world, message)

        message.delete.assert_awaited_once()


async def test_when_the_bot_stops_first_the_original_stays_and_the_message_is_resumed_later(world: World) -> None:
    message = make_message()
    world.sender.hold_server(2)
    task = asyncio.create_task(world.pipeline.handle(message))
    await settle()

    await world.queue.stop()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    message.delete.assert_not_awaited()
    assert world.store._distributed == []


#
#                                       GUARDS
#


async def test_a_message_that_comes_too_soon_is_deleted_and_the_user_is_told_once(world: World) -> None:
    first = make_message(message_id=1, content="one")
    second = make_message(message_id=2, content="two")
    third = make_message(message_id=3, content="three")

    await _handle(world, first)
    await _handle(world, second)
    await _handle(world, third)

    first.delete.assert_awaited_once()  # passed on, then deleted
    second.delete.assert_awaited_once()
    assert len(world.sender.delivered) == 3  # only the first message was sent
    text = last_await(second.channel.send)
    assert text.args[0] == translate(ENGLISH, "global_chat.hint.cooldown", mention="<@5>", seconds=3)
    assert text.kwargs["delete_after"] > 0
    assert pinged(second.channel.send) == {"parse": [], "users": [5]}  # the user it is for - and nobody else
    third.channel.send.assert_not_awaited()  # the hint itself cannot be spammed


async def test_the_same_message_twice_in_a_row_is_turned_down_and_nothing_is_started_by_it(world: World) -> None:
    first = make_message(message_id=1, content="Free nitro here!")
    repeated = make_message(message_id=2, content="Free nitro here!")
    other = make_message(message_id=3, content="something else")

    await _handle(world, first)
    delivered = len(world.sender.delivered)
    world.clock.advance(3.5)  # (the cooldown of the first message is over)
    await _handle(world, repeated)
    world.clock.advance(0.1)  # ... and the duplicate started none: a different message goes through at once
    await _handle(world, other)

    assert len(world.sender.delivered) == 2 * delivered  # the first and the other one, not the repeat
    repeated.delete.assert_awaited_once()  # (deleted like any message that is turned down)
    assert last_await(repeated.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.duplicate", mention="<@5>")
    other.channel.send.assert_not_awaited()  # (no cooldown hint)


async def test_the_same_message_of_the_user_before_is_turned_down_too_and_the_hint_says_so(world: World) -> None:
    first = make_message(message_id=1, author_id=5, content="Join my server!")
    copy = make_message(message_id=2, author_id=6, content="Join my server!")
    fine = make_message(message_id=3, author_id=6, content="Hello everybody")

    await _handle(world, first)
    delivered = len(world.sender.delivered)
    await _handle(world, copy)
    world.clock.advance(4)
    await _handle(world, fine)

    assert len(world.sender.delivered) == 2 * delivered  # the first and the different one, not the copy
    copy.delete.assert_awaited_once()
    assert last_await(copy.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.duplicate_other", mention="<@6>")


async def test_a_message_that_is_turned_down_for_another_reason_does_not_stop_the_user_from_sending_it_again(
    world: World,
) -> None:
    rejected_ids = {1}

    async def refuse(message: Any, _config: Any) -> Verdict | None:
        return Verdict("busy") if message.id in rejected_ids else None

    world.pipeline.add_guard(500, refuse)
    first = make_message(message_id=1, content="same text")
    again = make_message(message_id=2, content="same text")

    await _handle(world, first)
    assert world.sender.delivered == []  # (it was not passed on, so it is not remembered)
    world.clock.advance(60)
    await _handle(world, again)

    assert len(world.sender.delivered) > 0
    again.delete.assert_awaited_once()  # passed on, then deleted as always - not turned down


async def test_a_message_whose_files_are_the_same_is_a_duplicate_but_the_same_words_with_another_file_are_not(
    world: World,
) -> None:
    async def keep(_message: Any, _config: Any, draft: Draft) -> None:
        draft.attachments.append({"filename": "x"})

    world.pipeline.steps.append(keep)
    cat = SimpleNamespace(filename="cat.png", size=100)
    dog = SimpleNamespace(filename="dog.png", size=200)
    send = [
        make_message(message_id=1, content="look", attachments=[cat]),
        make_message(message_id=2, content="look", attachments=[dog]),
        make_message(message_id=3, content="look", attachments=[dog]),
    ]

    for message in send:
        world.clock.advance(5)
        await _handle(world, message)

    assert [bool(message.channel.send.await_count) for message in send] == [False, False, True]  # only the last is a repeat


async def test_guards_are_asked_in_the_order_of_their_priority_and_the_first_objection_decides(world: World) -> None:
    asked: list[str] = []

    def guard(name: str, verdict: Verdict | None) -> Any:
        async def check(_message: Any, _config: Any) -> Verdict | None:
            asked.append(name)
            return verdict

        return check

    world.pipeline.add_guard(500, guard("late", None))
    world.pipeline.add_guard(100, guard("ban", Verdict("busy")))
    world.pipeline.add_guard(150, guard("never asked", None))
    message = make_message()

    await _handle(world, message)

    assert asked == ["ban"]
    message.delete.assert_awaited_once()
    assert world.sender.delivered == []


async def test_a_held_message_stays_in_the_channel(world: World) -> None:
    world.pipeline.add_guard(100, AsyncMock(return_value=Verdict("busy", keep_message=True)))
    message = make_message()

    await _handle(world, message)

    message.delete.assert_not_awaited()
    message.channel.send.assert_awaited_once()


async def test_a_message_that_is_too_long_stays_where_it_is_with_a_hint_and_uses_up_no_cooldown(world: World) -> None:
    long = make_message(content="x" * (MESSAGE_MAX_LENGTH + 1))
    short = make_message(content="hello", message_id=2)

    await _handle(world, long)
    await _handle(world, short)  # no cooldown was used up by the one that was not sent

    long.delete.assert_not_awaited()
    assert last_await(long.channel.send).args[0] == translate(
        ENGLISH, "global_chat.hint.too_long", mention="<@5>", length=MESSAGE_MAX_LENGTH + 1, limit=MESSAGE_MAX_LENGTH
    )
    assert {job.message_id for job in world.sender.delivered} == {world.store._messages[0].id}
    assert [message.content for message in world.store._messages] == ["hello"]
    assert PRIORITY_FOREIGN < PRIORITY_LENGTH < PRIORITY_DUPLICATE


async def test_the_command_of_another_bot_is_left_alone_before_anything_else_looks_at_it(world: World) -> None:
    asked: list[str] = []

    async def late(message: Any, _config: Any) -> Verdict | None:
        asked.append(message.content)
        return None

    world.pipeline.add_guard(PRIORITY_VERIFICATION, late)  # (a new user would be held for the rules here)
    command, text = make_message(content=".help"), make_message(content="hello", message_id=2)

    await _handle(world, command)
    await _handle(world, text)  # no cooldown was used up by the command

    command.delete.assert_not_awaited()
    command.channel.send.assert_not_awaited()
    assert asked == ["hello"]
    assert len({job.message_id for job in world.sender.delivered}) == 1  # only the second one went to the servers
    assert [guard for _, guard in world.pipeline.guards][0] is prefix_command_guard
    assert PRIORITY_FOREIGN < PRIORITY_COOLDOWN < PRIORITY_VERIFICATION


@pytest.mark.parametrize("text", ["???", "...", "?!"])
async def test_a_message_of_only_question_marks_or_dots_is_sent(world: World, text: str) -> None:
    message = make_message(content=text)

    await _handle(world, message)

    message.channel.send.assert_not_awaited()
    assert world.sender.delivered != []


async def test_a_verdict_without_a_hint_deletes_silently(world: World) -> None:
    world.pipeline.add_guard(100, AsyncMock(return_value=Verdict()))
    message = make_message()

    await _handle(world, message)

    message.delete.assert_awaited_once()
    message.channel.send.assert_not_awaited()


async def test_a_guard_that_crashes_stops_the_message_instead_of_letting_it_through(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.pipeline.add_guard(100, AsyncMock(side_effect=RuntimeError("a bug")))
    message = make_message()

    with caplog.at_level(logging.ERROR, logger="discord"):
        await _handle(world, message)

    assert world.sender.delivered == []
    assert translate(ENGLISH, "global_chat.hint.error", mention="<@5>") == last_await(message.channel.send).args[0]
    assert "guard crashed" in caplog.text


async def test_a_hint_that_cannot_be_sent_is_no_problem(world: World) -> None:
    world.pipeline.add_guard(100, AsyncMock(return_value=Verdict("busy")))
    message = make_message()
    message.channel.send.side_effect = Forbidden(SimpleNamespace(status=403, reason="x"), "no")

    await _handle(world, message)

    message.delete.assert_awaited_once()


async def test_a_poll_and_an_empty_message_are_turned_down(world: World) -> None:
    poll, empty = make_message(poll=object()), make_message(content="  ", message_id=2)
    world.clock.advance(60)  # long enough for the hints to be sent again

    await _handle(world, poll)
    world.clock.advance(60)
    await _handle(world, empty)

    assert last_await(poll.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.poll", mention="<@5>")
    assert last_await(empty.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.empty", mention="<@5>")
    assert world.sender.delivered == []


#
#                                       BUILDING
#


async def test_the_steps_prepare_the_message_all_at_the_same_time(world: World) -> None:
    async def media(_message: Any, _config: Any, draft: Draft) -> None:
        draft.files.append(OutgoingFile("a.png", b"x"))
        draft.attachments.append({"filename": "a.png", "url": "https://cdn/a.png"})

    async def reply(_message: Any, _config: Any, draft: Draft) -> None:
        draft.reply = ReplyPreview("Bob", "hi")
        draft.reply_to_id = 123

    world.pipeline.steps.extend([media, reply])

    attachment = SimpleNamespace(filename="a.png", size=1)
    await _handle(world, make_message(content="", attachments=[attachment]))  # the steps handle the attachment

    record = world.store._messages[0]
    assert record.attachments == [{"filename": "a.png", "url": "https://cdn/a.png"}]
    assert record.reply_to_id == 123
    assert world.sender.delivered[0].payload.files == (OutgoingFile("a.png", b"x"),)


async def test_the_previews_that_the_steps_find_are_part_of_what_every_server_gets(world: World) -> None:
    async def previews(_message: Any, _config: Any, draft: Draft) -> None:
        draft.cards.append(LinkCard("https://example.com/p", "A fine page"))

    world.pipeline.steps.append(previews)

    await _handle(world, make_message())

    (embed,) = world.sender.delivered[0].payload.embeds
    assert embed.fields[0].value.startswith(
        "`🔗` **› Link Shared!**\n[A fine page](https://example.com/p)\n\n[`📍` Join Server]("
    )


async def test_a_step_that_objects_turns_the_message_down(world: World) -> None:
    async def objecting(_message: Any, _config: Any, draft: Draft) -> None:
        draft.rejection = Verdict("busy")

    world.pipeline.steps.append(objecting)
    message = make_message()

    await _handle(world, message)

    assert world.sender.delivered == []
    message.delete.assert_awaited_once()
    assert world.store._messages == []


async def test_a_step_that_crashes_turns_the_message_down_and_does_not_lose_the_others(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    ran: list[str] = []

    async def crashing(_message: Any, _config: Any, _draft: Draft) -> None:
        raise RuntimeError("a bug")

    async def fine(_message: Any, _config: Any, _draft: Draft) -> None:
        ran.append("fine")

    world.pipeline.steps.extend([crashing, fine])
    message = make_message()

    with caplog.at_level(logging.ERROR, logger="discord"):
        await _handle(world, message)

    assert ran == ["fine"]
    assert world.sender.delivered == []
    assert translate(ENGLISH, "global_chat.hint.error", mention="<@5>") == last_await(message.channel.send).args[0]
    assert "build step crashed" in caplog.text


async def test_stickers_become_media_and_a_lottie_sticker_is_refused(world: World) -> None:
    png = SimpleNamespace(id=1, format=StickerFormatType.png, url="https://cdn/sticker.png")
    lottie = SimpleNamespace(id=2, format=StickerFormatType.lottie, url="https://cdn/sticker.json")

    await _handle(world, make_message(content="", stickers=[png]))
    payload = world.sender.delivered[0].payload
    assert payload.embeds[0].image.url == "https://cdn/sticker.png"
    assert world.store._messages[0].attachments == [{"kind": "url", "source": "sticker", "url": "https://cdn/sticker.png"}]

    world.sender.delivered.clear()
    world.clock.advance(60)
    refused = make_message(content="", stickers=[lottie], message_id=2)
    await _handle(world, refused)
    assert world.sender.delivered == []
    assert last_await(refused.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.sticker", mention="<@5>")


#
#                                       BACKPRESSURE
#


# noinspection PyUnresolvedReferences
async def test_an_overfull_queue_slows_the_intake_down_and_turns_a_message_away_after_a_while(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline_module, "INTAKE_WAIT_SECONDS", 2.0)
    monkeypatch.setattr(pipeline_module, "INTAKE_POLL_SECONDS", 0.5)
    sleeps = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleeps)
    monkeypatch.setattr(type(world.queue), "saturated", property(lambda self: True))
    message = make_message()

    await world.pipeline.handle(message)

    assert sleeps.await_count == 4
    assert last_await(message.channel.send).args[0] == translate(ENGLISH, "global_chat.hint.busy", mention="<@5>")
    message.delete.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_a_queue_that_has_room_again_lets_the_message_through(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([True, True, False])
    monkeypatch.setattr(type(world.queue), "saturated", property(lambda self: next(answers, False)))
    sleeps = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleeps)

    assert await world.pipeline._wait_for_room() is True
    assert sleeps.await_count == 2


#
#                                       RESUMING
#


def _pending(
    message_id: int = 100, *, age: timedelta = timedelta(seconds=5), author_id: int | None = 5, xp: int = 0
) -> MessageRecord:
    created = utc_now() - age
    attachments = [{"url": "https://cdn/a.png", "filename": "a.png"}, {"filename": "no url"}]
    return MessageRecord(
        message_id,
        MessageType.USER,
        author_id,
        1,
        10,
        777,
        "hello",
        attachments,
        None,
        MessageStatus.PENDING,
        created,
        xp=xp,
    )


# noinspection PyUnresolvedReferences
async def test_unfinished_messages_are_sent_to_the_servers_that_have_no_copy_and_their_originals_are_deleted(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _pending()
    monkeypatch.setattr(pipeline_module, "pending_messages", AsyncMock(return_value=[record]))
    monkeypatch.setattr(
        pipeline_module,
        "get_deliveries",
        AsyncMock(return_value=[DeliveryRecord(100, 1, 10, 900, DeliveryStatus.SENT, NOW)]),
    )
    monkeypatch.setattr(pipeline_module, "set_messages_status", status := AsyncMock())
    world.client.get_user.return_value = SimpleNamespace(
        global_name=None, name="alice", display_avatar=SimpleNamespace(url="https://cdn/alice.png")
    )
    original = MagicMock()
    original.delete = AsyncMock()
    channel = MagicMock()
    channel.get_partial_message.return_value = original
    world.client.get_channel.return_value = channel

    assert await world.pipeline.resume_pending() == 1
    await settle(60)

    assert sorted(job.guild_id for job in world.sender.delivered) == [2, 3]  # server 1 has its copy already
    channel.get_partial_message.assert_called_once_with(777)
    original.delete.assert_awaited_once()
    assert world.store._distributed == [100]
    status.assert_awaited_once_with([], MessageStatus.DISTRIBUTED)
    assert world.sender.delivered[0].payload.embeds[0].title == "`👤` › alice"


# noinspection PyUnresolvedReferences
async def test_messages_that_are_too_old_or_have_no_author_are_given_up(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _pending(1, age=timedelta(hours=2))
    anonymous = _pending(2, author_id=None)
    monkeypatch.setattr(pipeline_module, "pending_messages", AsyncMock(return_value=[stale, anonymous]))
    monkeypatch.setattr(pipeline_module, "set_messages_status", status := AsyncMock())
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))

    assert await world.pipeline.resume_pending() == 0

    status.assert_awaited_once_with([1, 2], MessageStatus.DISTRIBUTED)
    assert world.sender.delivered == []
    assert world.experience.stats_of(5) is None  # no server ever got it


# noinspection PyUnresolvedReferences
async def test_a_message_that_is_given_up_counts_if_a_server_got_it_before(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _pending(1, age=timedelta(hours=2), xp=20)
    monkeypatch.setattr(pipeline_module, "pending_messages", AsyncMock(return_value=[stale]))
    monkeypatch.setattr(pipeline_module, "set_messages_status", AsyncMock())
    sent = [DeliveryRecord(1, 2, 20, 900, DeliveryStatus.SENT, NOW)]
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=sent))

    await world.pipeline.resume_pending()

    assert world.experience.stats_of(5) == UserStats(20, 1)


# noinspection PyUnresolvedReferences
async def test_a_resumed_message_of_an_unknown_user_and_without_an_original_still_goes_out(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _pending()
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))
    world.client.get_user.return_value = None
    world.client.get_channel.return_value = None

    await world.pipeline._resume(record)

    assert len(world.sender.delivered) == 3
    assert world.sender.delivered[0].payload.embeds[0].title == "`👤` › ?"
    assert world.store._distributed == [100]


@pytest.mark.parametrize("kind", ["no channel", "no message", "no get_partial_message", "forbidden"])
async def test_the_original_of_a_resumed_message_is_deleted_only_when_it_can_be(world: World, kind: str) -> None:
    record = _pending()
    if kind == "no message":
        record = replace(record, origin_message_id=None)
    channel: Any = MagicMock()
    original = MagicMock()
    original.delete = AsyncMock(side_effect=Forbidden(SimpleNamespace(status=403, reason="x"), "no"))
    channel.get_partial_message.return_value = original
    world.client.get_channel.return_value = None if kind == "no channel" else channel
    if kind == "no get_partial_message":
        world.client.get_channel.return_value = object()

    await world.pipeline._delete_origin(record)

    assert channel.get_partial_message.call_count == (1 if kind == "forbidden" else 0)


async def test_a_message_of_the_same_author_right_after_one_starts_with_a_line_in_the_plain_design(world: World) -> None:
    connect(world.runtime_stub, 2, 20, language=ENGLISH, design=MessageDesign.PLAIN)

    for text, author_id in (("one", 5), ("two", 5), ("three", 6)):
        await _handle(world, make_message(content=text, author_id=author_id))
        world.clock.advance(5)  # (the cooldown)

    plain = [job.payload.view.children[0] for job in world.sender.delivered if job.guild_id == 2]
    assert [isinstance(first, Separator) for first in plain] == [False, True, False]


async def test_every_server_gets_its_design_and_the_picture_with_the_status_of_the_author(world: World) -> None:
    connect(world.runtime_stub, 2, 20, language=ENGLISH, design=MessageDesign.CONTAINER)
    connect(world.runtime_stub, 3, 30, language=ENGLISH, design=MessageDesign.CONTAINER)

    async def avatar(_message: Any, _config: Any, draft: Draft) -> None:
        draft.status_avatar = OutgoingFile("avatar.webp", b"picture")

    world.pipeline.steps.append(avatar)

    await _handle(world, make_message(content="hi"))

    by_guild = {job.guild_id: job.payload for job in world.sender.delivered}
    assert by_guild[1].design is MessageDesign.CLASSIC
    assert by_guild[2].design is MessageDesign.CONTAINER
    assert by_guild[2] is by_guild[3]  # one message for everybody with the same design and language
    for payload in by_guild.values():  # both designs show the picture with the status
        assert payload.status_avatar and [file.filename for file in payload.files] == ["avatar.webp"]


async def test_servers_with_the_same_template_get_the_same_message_in_it(world: World) -> None:
    mine = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": "A {bot.name} {message}"}])
    other = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": "B {message}"}])
    one, three = world.registry.get(1), world.registry.get(3)
    assert one is not None and three is not None
    world.registry.set_custom_design(1, one.language, mine)
    world.registry.set_custom_design(3, three.language, mine)

    await _handle(world, make_message(content="hello"))

    by_guild = {job.guild_id: job.payload for job in world.sender.delivered}
    assert by_guild[1] is by_guild[3] and by_guild[1].design is MessageDesign.CUSTOM_CONTAINER
    assert [item.content for item in by_guild[1].view.walk_children()][0] == "A Clank hello"
    assert by_guild[2].design is MessageDesign.CLASSIC

    world.sender.delivered.clear()
    world.registry.set_custom_design(3, three.language, other)
    world.clock.advance(100)
    await _handle(world, make_message(content="again"))

    by_guild = {job.guild_id: job.payload for job in world.sender.delivered}
    assert by_guild[1] is not by_guild[3]


#
#                                       EXPERIENCE
#


async def test_a_passed_on_message_counts_and_is_rewarded(world: World) -> None:
    await _handle(world, make_message())

    assert world.experience.stats_of(5) == UserStats(20, 1)
    (record,) = world.store._messages
    assert record.xp == 20  # kept with the message, so it can be taken back


@pytest.mark.parametrize(("level", "goes"), [(24, False), (25, True)])
async def test_the_cooldown_of_a_higher_rank_is_shorter(world: World, level: int, goes: bool) -> None:
    world.experience.credit(_pending(xp=total_xp_for(level)))

    await _handle(world, make_message(content="first one"))
    world.sender.delivered.clear()
    world.clock.advance(2.6)  # (the cooldown is 3 seconds, 2.55 from the rank of level 25 on)
    await _handle(world, make_message(content="second one", message_id=2))

    assert bool(world.sender.delivered) is goes


async def test_the_message_shows_the_level_of_its_author(world: World) -> None:
    world.experience.credit(_pending(xp=500))

    await _handle(world, make_message())

    author = world.sender.delivered[0].payload.embeds[0].author
    assert author.name.endswith(" 🗴 Level - 5") and author.icon_url == "https://i.imgur.com/6kDYukb.png"
    assert world.experience.stats_of(5) == UserStats(520, 2)


def _rank_line(language: SupportedLanguage, level: int) -> str:
    """The line above a message of the classic design, for somebody of the first rank."""
    name: str = translate(language, "global_chat.ranks.names.newcomer")
    return translate(language, "global_chat.message.rank", rank=name, level=level)


def _authors_shown(world: World) -> None:
    """Check that every server says beside the level of the author, in its language, that level 2 was reached."""
    assert world.sender.delivered
    for job in world.sender.delivered:
        config = world.registry.get(job.guild_id)
        assert config is not None
        expected: str = translate(config.language, "global_chat.message.level_up", line=_rank_line(config.language, 2))
        assert job.payload.embeds[0].author.name == expected


async def test_the_message_that_reaches_a_level_says_so_and_the_next_one_does_not(world: World) -> None:
    world.experience.credit(_pending(xp=90))

    await _handle(world, make_message(content="first one"))
    _authors_shown(world)

    world.sender.delivered.clear()
    world.clock.advance(100)
    await _handle(world, make_message(content="second one"))

    shown = {job.payload.embeds[0].author.name for job in world.sender.delivered}
    assert shown and all(name.endswith(" 🗴 Level - 2") for name in shown)


async def test_a_resumed_message_says_that_it_reached_a_level_too(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))
    world.client.get_user.return_value = None
    world.client.get_channel.return_value = None
    world.experience.credit(_pending(xp=90))

    await world.pipeline._resume(_pending(message_id=101, xp=18))

    _authors_shown(world)


async def test_a_message_that_reached_nobody_does_not_count(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline_module, "new_message_id", lambda: 500)
    for guild_id in (1, 2, 3):
        world.sender.fail(guild_id, 500, PermanentError("refused"))

    await _handle(world, make_message())

    assert world.experience.stats_of(5) is None


async def test_a_resumed_message_counts_when_it_is_finished(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))
    world.client.get_user.return_value = None
    world.client.get_channel.return_value = None

    await world.pipeline._resume(_pending(xp=18))

    assert world.experience.stats_of(5) == UserStats(18, 1)


async def test_a_resumed_message_that_reaches_no_server_does_not_count(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))
    world.client.get_user.return_value = None
    world.client.get_channel.return_value = None
    for guild_id in (1, 2, 3):
        world.sender.fail(guild_id, 100, PermanentError("refused"))

    await world.pipeline._resume(_pending(xp=18))

    assert world.experience.stats_of(5) is None
