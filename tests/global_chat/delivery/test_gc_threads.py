import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import (
    Forbidden,
    ForumChannel,
    HTTPException,
    NotFound,
    Object,
    Permissions,
    StageChannel,
    TextChannel,
    Thread,
    VoiceChannel,
)
from discord.utils import MISSING

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.enums.global_chat import DeliveryStatus, GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common import registry as registry_module
from features.global_chat.common.channels import is_chat_channel, is_webhook_channel, webhook_channel_of
from features.global_chat.common.permissions import SETUP_PERMISSIONS, missing_permissions, required_permissions
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.delivery.jobs import (
    DeliveryAction,
    DeliveryJob,
    PermanentError,
    TargetGoneError,
    TargetPausedError,
    TransientError,
)
from features.global_chat.delivery.threads import ThreadState, ThreadWatcher
from features.global_chat.entrypoints import lifecycle as lifecycle_module
from features.global_chat.entrypoints.lifecycle import GlobalChatLifecycle
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult, resolve_channel, set_up
from features.global_chat.setup.setup_texts import permission_checklist, setup_text
from tests.global_chat.delivery.test_gc_sender import Harness as SenderHarness

# noinspection PyProtectedMember
from tests.global_chat.message_flow.test_gc_pipeline import World, _handle
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ScriptedSender, job, last_await, make_queue
from tests.global_chat.runtime_support import NOW, connect, make_runtime
from tests.global_chat.setup.test_gc_setup_service import Env

ENGLISH = SupportedLanguage.ENGLISH
PARENT_ID, THREAD_ID = 40, 50


def _http(status: int = 400, code: int = 0, kind: type[HTTPException] = HTTPException) -> HTTPException:
    return kind(SimpleNamespace(status=status, reason="x", headers={}), {"code": code, "message": "text"})


def _thread(
    thread_id: int = THREAD_ID,
    *,
    parent: Any = "text",
    archived: bool = False,
    locked: bool = False,
    member: bool = True,
) -> Any:
    """A thread of a text channel (`parent` can be given, or `None` for a parent the bot does not know)."""
    if parent == "text":
        parent = MagicMock(spec=TextChannel)
        parent.id = PARENT_ID
    thread = MagicMock(spec=Thread)
    thread.id = thread_id
    thread.parent = parent
    thread.archived, thread.locked = archived, locked
    thread.me = MagicMock() if member else None
    thread.join = AsyncMock()

    async def edit(**changes: Any) -> Any:
        thread.archived = changes.get("archived", thread.archived)
        return thread

    thread.edit = AsyncMock(side_effect=edit)
    return thread


#
#                                       CHANNELS AND PERMISSIONS
#


@pytest.mark.parametrize("kind", [TextChannel, ForumChannel])
def test_a_thread_of_a_text_channel_or_a_forum_can_be_a_chat(kind: type) -> None:
    parent = MagicMock(spec=kind)

    assert is_chat_channel(_thread(parent=parent)) is True


@pytest.mark.parametrize("parent", [MagicMock(spec=VoiceChannel), MagicMock(spec=StageChannel), None])
def test_a_thread_whose_channel_is_unknown_or_not_a_text_channel_is_no_chat(parent: Any) -> None:
    assert is_chat_channel(_thread(parent=parent)) is False


def test_a_forum_itself_is_no_chat_but_it_can_hold_a_webhook() -> None:
    forum = MagicMock(spec=ForumChannel)

    assert is_chat_channel(forum) is False
    assert is_webhook_channel(forum) is True
    assert is_webhook_channel(MagicMock(spec=TextChannel)) is True
    assert is_webhook_channel(_thread()) is False
    assert is_webhook_channel(None) is False


def test_the_webhook_of_a_thread_belongs_to_its_channel() -> None:
    thread, channel = _thread(), MagicMock(spec=TextChannel)

    assert webhook_channel_of(thread) is thread.parent
    assert webhook_channel_of(channel) is channel


def test_a_thread_needs_the_permission_to_send_in_threads_and_no_description() -> None:
    thread, channel = _thread(), MagicMock(spec=TextChannel)

    in_thread = required_permissions(thread)

    assert required_permissions(channel) == SETUP_PERMISSIONS
    assert "send_messages_in_threads" in in_thread
    assert "send_messages" not in in_thread
    assert "manage_channels" not in in_thread
    assert len(in_thread) == len(SETUP_PERMISSIONS) - 1


def test_the_missing_permissions_of_a_thread_are_checked_against_what_it_needs() -> None:
    thread = _thread()
    thread.permissions_for.return_value = Permissions.all() ^ Permissions(send_messages_in_threads=True)

    assert missing_permissions(thread, MagicMock()) == ["send_messages_in_threads"]

    thread.permissions_for.return_value = Permissions(manage_channels=False, send_messages=False)
    assert "send_messages" not in missing_permissions(thread, MagicMock())


def test_the_checklist_shows_the_permissions_of_the_channel_that_was_chosen() -> None:
    required = required_permissions(_thread())

    lines = permission_checklist(ENGLISH, ("send_messages_in_threads",), required).splitlines()

    assert len(lines) == len(required)
    assert "- `❌` ~ Send Messages in Threads" in lines
    assert not any("Manage Channels" in line for line in lines)


#
#                                       THE REGISTRY
#


def _record(guild_id: int = 1, channel_id: int = THREAD_ID, parent: int | None = PARENT_ID) -> GuildRecord:
    return GuildRecord(guild_id, channel_id, 100 + guild_id, "token", "abc", GuildStatus.ACTIVE, None, NOW, parent)


def test_a_chat_in_a_thread_is_found_by_the_thread_and_by_its_channel() -> None:
    registry = GuildRegistry()

    config = registry.put(_record(), ENGLISH)

    assert (config.thread_id, config.parent_channel_id) == (THREAD_ID, PARENT_ID)
    assert registry.for_channel(THREAD_ID) is config
    assert registry.for_parent(PARENT_ID) is config
    assert registry.for_parent(THREAD_ID) is None
    assert registry.for_channel(PARENT_ID) is None  # the channel of the thread is no chat channel


def test_a_chat_in_a_channel_has_no_thread() -> None:
    registry = GuildRegistry()

    config = registry.put(_record(channel_id=10, parent=None), ENGLISH)

    assert config.thread_id is None
    assert registry.for_parent(10) is None


def test_moving_or_removing_a_thread_chat_forgets_its_channel() -> None:
    registry = GuildRegistry()
    registry.put(_record(), ENGLISH)

    registry.put(_record(channel_id=10, parent=None), ENGLISH)  # moved to a channel
    assert registry.for_parent(PARENT_ID) is None
    assert registry.for_channel(THREAD_ID) is None

    registry.put(_record(), ENGLISH)
    assert registry.remove(1) is not None
    assert registry.for_parent(PARENT_ID) is None


# noinspection PyUnresolvedReferences
async def test_the_channels_of_the_threads_are_known_after_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry_module, "list_guilds", AsyncMock(return_value=[_record(1), _record(2, 20, None)]))
    monkeypatch.setattr(registry_module, "list_guild_languages", AsyncMock(return_value={}))
    registry = GuildRegistry()

    await registry.load()

    found = registry.for_parent(PARENT_ID)
    assert found is not None
    assert found.guild_id == 1


def test_a_server_whose_thread_is_locked_receives_nothing_until_it_is_unlocked() -> None:
    registry = GuildRegistry()
    registry.put(_record(1), ENGLISH)
    registry.put(_record(2, 20, None), ENGLISH)

    locked = registry.set_thread_locked(1, True)
    assert locked is not None
    assert (locked.is_active, locked.receives) == (True, False)
    assert [config.guild_id for config in registry.active()] == [2]
    assert registry.all()[0].thread_locked is True  # still connected

    registry.set_thread_locked(1, False)
    assert sorted(config.guild_id for config in registry.active()) == [1, 2]
    assert registry.set_thread_locked(99, True) is None


def test_the_lock_survives_a_change_of_the_state_or_the_invite() -> None:
    registry = GuildRegistry()
    registry.put(_record(), ENGLISH)
    registry.set_thread_locked(1, True)

    registry.set_status(1, GuildStatus.CLOSED)
    changed = registry.set_invite(1, "new")

    assert changed is not None
    assert changed.thread_locked is True


#
#                                       THE WATCHER
#


class Watching:
    def __init__(self) -> None:
        self.runtime = make_runtime()
        self.config = connect(self.runtime, 1, THREAD_ID, parent=PARENT_ID)
        self.plain = connect(self.runtime, 2, 20)
        self.client = MagicMock()
        self.registry = self.runtime.registry
        self.watcher = ThreadWatcher(self.client, self.registry)
        self.thread = _thread()
        self.client.fetch_channel = AsyncMock(return_value=self.thread)

    def config_now(self) -> Any:
        return self.registry.get(1)


@pytest.fixture
def watching() -> Watching:
    return Watching()


def test_nothing_is_known_about_a_thread_until_somebody_says(watching: Watching) -> None:
    assert watching.watcher.state(1) == ThreadState(archived=False, locked=False)


def test_the_state_of_a_thread_is_remembered_and_a_lock_leaves_the_server_out(watching: Watching) -> None:
    watching.watcher.update(1, archived=True, locked=True)

    assert watching.watcher.state(1) == ThreadState(True, True)
    assert watching.config_now().receives is False

    watching.watcher.update(1, archived=False, locked=False)
    assert watching.config_now().receives is True


def test_a_lock_that_discord_reports_keeps_what_is_known_about_the_archive(watching: Watching) -> None:
    watching.watcher.update(1, archived=True, locked=False)

    watching.watcher.mark_locked(1)

    assert watching.watcher.state(1) == ThreadState(True, True)


def test_a_new_thread_chat_takes_the_state_of_its_thread_and_a_channel_chat_forgets_it(watching: Watching) -> None:
    watching.watcher.track(watching.config, _thread(archived=True, locked=True))
    assert watching.watcher.state(1) == ThreadState(True, True)

    watching.watcher.track(watching.config, None)
    assert watching.watcher.state(1) == ThreadState()

    watching.watcher.update(1, archived=True, locked=False)
    watching.watcher.forget(1)
    watching.watcher.forget(99)
    assert watching.watcher.state(1) == ThreadState()


def test_the_gateway_tells_when_a_thread_is_archived_locked_or_open_again(watching: Watching) -> None:
    watching.watcher.on_thread_update(THREAD_ID, {"thread_metadata": {"archived": True, "locked": True}})
    assert watching.watcher.state(1) == ThreadState(True, True)
    assert watching.config_now().receives is False

    watching.watcher.on_thread_update(THREAD_ID, {"thread_metadata": {"archived": False}})
    assert watching.watcher.state(1) == ThreadState(False, False)
    assert watching.config_now().receives is True

    watching.watcher.on_thread_update(THREAD_ID, {})  # no metadata: open
    assert watching.watcher.state(1) == ThreadState()


def test_the_change_of_a_thread_that_is_no_chat_is_ignored(watching: Watching) -> None:
    watching.watcher.on_thread_update(777, {"thread_metadata": {"locked": True}})  # some other thread
    watching.watcher.on_thread_update(20, {"thread_metadata": {"locked": True}})  # the chat of server 2 is no thread

    assert watching.watcher.state(1) == ThreadState()
    assert watching.watcher.state(2) == ThreadState()


async def test_the_state_of_every_thread_is_read_once_at_the_start(
    watching: Watching, caplog: pytest.LogCaptureFixture
) -> None:
    watching.thread.locked = True
    connect(watching.runtime, 3, 60, parent=PARENT_ID + 1)
    watching.client.fetch_channel = AsyncMock(side_effect=[watching.thread, _http(500)])

    with caplog.at_level(logging.INFO, logger="discord"):
        await watching.watcher.load()

    assert watching.client.fetch_channel.await_count == 2  # the chat in a channel (server 2) is not asked about
    assert watching.watcher.state(1).locked is True
    assert "Could not read the thread" in caplog.text


async def test_a_channel_that_is_no_thread_cannot_be_read_as_one(
    watching: Watching, caplog: pytest.LogCaptureFixture
) -> None:
    watching.client.fetch_channel = AsyncMock(return_value=MagicMock(spec=TextChannel))

    with pytest.raises(TransientError):
        await watching.watcher.refresh(watching.config)

    with caplog.at_level(logging.INFO, logger="discord"):
        await watching.watcher.load()
    assert "Could not read the thread" in caplog.text


async def test_a_thread_that_is_gone_is_a_not_found_for_the_caller_to_translate(watching: Watching) -> None:
    watching.client.fetch_channel = AsyncMock(side_effect=_http(404, 10003, NotFound))

    with pytest.raises(NotFound):
        await watching.watcher.refresh(watching.config)


async def test_an_open_thread_needs_nothing_before_a_message(watching: Watching) -> None:
    await watching.watcher.prepare(watching.config)

    watching.client.fetch_channel.assert_not_awaited()


async def test_a_locked_thread_is_refused_before_anything_is_asked(watching: Watching) -> None:
    watching.watcher.update(1, archived=False, locked=True)

    with pytest.raises(TargetPausedError) as raised:
        await watching.watcher.prepare(watching.config)

    assert raised.value.reason == "thread_locked"
    watching.client.fetch_channel.assert_not_awaited()


async def test_an_archived_thread_is_unarchived_before_a_message(watching: Watching) -> None:
    watching.thread.archived = True
    watching.watcher.update(1, archived=True, locked=False)

    await watching.watcher.prepare(watching.config)

    assert last_await(watching.thread.edit).kwargs["archived"] is False
    assert watching.watcher.state(1) == ThreadState(False, False)


async def test_a_thread_that_was_locked_meanwhile_is_not_unarchived(watching: Watching) -> None:
    watching.thread.archived, watching.thread.locked = True, True
    watching.watcher.update(1, archived=True, locked=False)  # (the lock was not known yet)

    with pytest.raises(TargetPausedError):
        await watching.watcher.prepare(watching.config)

    watching.thread.edit.assert_not_awaited()
    assert watching.config_now().receives is False


async def test_a_thread_that_is_not_archived_needs_no_recovery(watching: Watching) -> None:
    assert await watching.watcher.recover(watching.config) is False

    watching.thread.edit.assert_not_awaited()


async def test_a_thread_the_bot_may_not_unarchive_counts_as_a_forbidden_target(watching: Watching) -> None:
    watching.thread.archived = True
    watching.thread.edit = AsyncMock(side_effect=_http(403, 50013, Forbidden))

    with pytest.raises(TargetGoneError) as raised:
        await watching.watcher.recover(watching.config)

    assert (raised.value.reason, raised.value.definitive) == ("forbidden", False)


#
#                                       THE SENDER
#


class Threaded(SenderHarness):
    """The sender harness with a server whose chat runs in a thread (server 7) next to one in a channel (server 1)."""

    # noinspection PyProtectedMember
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(monkeypatch)
        config = self.registry.put(
            GuildRecord(7, THREAD_ID, 100, "token-7", None, GuildStatus.ACTIVE, None, NOW, PARENT_ID), ENGLISH
        )
        self.sender._webhook(config)  # its webhook is the one `self.webhook` is, so a test can set it up before the send

    @staticmethod
    def job(action: DeliveryAction = DeliveryAction.SEND, **fields: Any) -> DeliveryJob:
        from core.enums.global_chat import QueuePriority
        from features.global_chat.delivery.outgoing import OutgoingMessage

        return DeliveryJob(7, 42, action, QueuePriority.USER_MESSAGE, OutgoingMessage(content="hi"), **fields)


@pytest.fixture
def threaded(monkeypatch: pytest.MonkeyPatch) -> Threaded:
    return Threaded(monkeypatch)


async def test_a_message_for_a_thread_is_sent_into_it(threaded: Threaded) -> None:
    await threaded.sender.deliver(threaded.job())

    thread = last_await(threaded.webhook.send).kwargs["thread"]
    assert isinstance(thread, Object)
    assert thread.id == THREAD_ID
    threaded.threads.prepare.assert_awaited_once()


async def test_a_message_for_a_channel_is_sent_without_a_thread_and_without_looking_at_threads(threaded: Threaded) -> None:
    from core.enums.global_chat import QueuePriority
    from features.global_chat.delivery.outgoing import OutgoingMessage

    await threaded.sender.deliver(
        DeliveryJob(1, 42, DeliveryAction.SEND, QueuePriority.USER_MESSAGE, OutgoingMessage(content="x"))
    )

    assert last_await(threaded.webhook.send).kwargs["thread"] is MISSING
    threaded.threads.prepare.assert_not_awaited()


async def test_nothing_is_sent_into_a_locked_thread(threaded: Threaded) -> None:
    threaded.threads.prepare.side_effect = TargetPausedError("thread_locked")

    with pytest.raises(TargetPausedError):
        await threaded.sender.deliver(threaded.job())

    threaded.webhook.send.assert_not_awaited()


async def test_a_thread_that_was_archived_unnoticed_is_unarchived_and_the_message_is_sent_again(threaded: Threaded) -> None:
    threaded.threads.recover.return_value = True
    threaded.webhook.send.side_effect = [_http(400, 50083), SimpleNamespace(id=888)]

    assert await threaded.sender.deliver(threaded.job()) == 888

    assert threaded.webhook.send.await_count == 2
    threaded.threads.recover.assert_awaited_once()


async def test_a_refusal_that_has_nothing_to_do_with_the_thread_stays_a_refusal(threaded: Threaded) -> None:
    threaded.webhook.send.side_effect = _http(400, 50035)  # recover finds nothing to open

    with pytest.raises(PermanentError):
        await threaded.sender.deliver(threaded.job())

    assert threaded.webhook.send.await_count == 1


async def test_a_thread_that_turns_out_to_be_locked_pauses_the_delivery(threaded: Threaded) -> None:
    threaded.webhook.send.side_effect = _http(400, 160005)
    threaded.threads.recover.side_effect = TargetPausedError("thread_locked")

    with pytest.raises(TargetPausedError):
        await threaded.sender.deliver(threaded.job())


async def test_other_errors_do_not_make_the_sender_look_at_the_thread(threaded: Threaded) -> None:
    threaded.webhook.send.side_effect = _http(500)

    with pytest.raises(TransientError):
        await threaded.sender.deliver(threaded.job())

    threaded.threads.recover.assert_not_awaited()


async def test_a_second_refusal_after_unarchiving_is_not_tried_a_third_time(threaded: Threaded) -> None:
    threaded.threads.recover.return_value = True
    threaded.webhook.send.side_effect = [_http(400, 50083), _http(400, 50083)]

    with pytest.raises(PermanentError):
        await threaded.sender.deliver(threaded.job())

    assert threaded.webhook.send.await_count == 2


async def test_an_edit_and_a_delete_reach_the_copy_in_the_thread_and_unarchive_it_if_they_must(threaded: Threaded) -> None:
    from features.global_chat.delivery.outgoing import OutgoingMessage

    edit = threaded.job(DeliveryAction.EDIT, copy_id=9)
    object.__setattr__(edit, "payload", OutgoingMessage(content="new"))
    await threaded.sender.deliver(edit)
    await threaded.sender.deliver(threaded.job(DeliveryAction.DELETE, copy_id=9))

    assert last_await(threaded.webhook.edit_message).kwargs["thread"].id == THREAD_ID
    assert last_await(threaded.webhook.delete_message).kwargs["thread"].id == THREAD_ID
    threaded.threads.prepare.assert_not_awaited()  # editing is no reason to open a thread - only a refusal is

    threaded.threads.recover.return_value = True
    threaded.webhook.delete_message.side_effect = [_http(400, 50083), None]
    await threaded.sender.deliver(threaded.job(DeliveryAction.DELETE, copy_id=9))
    assert threaded.webhook.delete_message.await_count == 3


async def test_the_queue_skips_a_delivery_to_a_locked_thread_without_counting_it_against_the_server() -> None:
    sender = ScriptedSender()
    gone: list[Any] = []
    queue, _ = make_queue(sender, workers=1, gone=gone, forbidden_strikes=1)
    sender.fail(10, 1, TargetPausedError("thread_locked"))
    queue.start()

    first = await queue.enqueue_batch(1, [job(10, 1)]).wait()
    second = await queue.enqueue_batch(2, [job(10, 2)]).wait()

    assert (first.outcomes[10].status, first.outcomes[10].reason) == (DeliveryStatus.SKIPPED, "thread_locked")
    assert second.outcomes[10].status is DeliveryStatus.SENT  # the server is not disabled
    assert gone == []
    await queue.stop()


#
#                                       THE SETUP
#


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Env:
    env = Env(monkeypatch)
    env.channel.id = PARENT_ID  # the channel the thread belongs to
    env.get_guild.return_value = _record()
    return env


def _in_thread(env: Env, **fields: Any) -> Any:
    return _thread(parent=env.channel, **fields)


async def test_a_thread_gets_the_webhook_and_the_invite_of_its_channel_and_sends_into_the_thread(env: Env) -> None:
    thread = _in_thread(env)

    result = await set_up(env.runtime, env.guild, thread)

    assert result.outcome is SetupOutcome.DONE
    assert last_await(env.find_webhook).args[0] is env.channel
    assert last_await(env.ensure_invite).args[1] is env.channel
    assert last_await(env.save_guild).args == (1, THREAD_ID, 100, "token", "abc", PARENT_ID)
    config = env.runtime.registry.get(1)
    assert config is not None
    assert (config.thread_id, config.parent_channel_id) == (THREAD_ID, PARENT_ID)
    assert result.thread_locked is False
    assert required_permissions(thread) == result.required


async def test_an_archived_thread_is_unarchived_and_the_bot_joins_it(env: Env) -> None:
    thread = _in_thread(env, archived=True, member=False)

    await set_up(env.runtime, env.guild, thread)

    assert last_await(thread.edit).kwargs["archived"] is False
    thread.join.assert_awaited_once()
    assert env.runtime.threads.state(1).archived is False


async def test_a_locked_thread_is_set_up_but_nothing_is_sent_until_it_is_unlocked(env: Env) -> None:
    thread = _in_thread(env, archived=True, locked=True, member=False)

    result = await set_up(env.runtime, env.guild, thread)

    assert (result.outcome, result.thread_locked) == (SetupOutcome.DONE, True)
    thread.edit.assert_not_awaited()
    thread.join.assert_not_awaited()
    assert result.config is not None
    assert result.config.receives is False
    assert env.runtime.registry.active() == ()
    assert translate(ENGLISH, "global_chat.setup.thread_locked_note") in setup_text(ENGLISH, result, "<#50>")


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_a_thread_that_cannot_be_opened_does_not_stop_the_setup(env: Env, error: type[HTTPException]) -> None:
    thread = _in_thread(env, archived=True)
    thread.edit = AsyncMock(side_effect=_http(403, 50013, error))

    assert (await set_up(env.runtime, env.guild, thread)).outcome is SetupOutcome.DONE


async def test_a_thread_without_a_known_channel_is_refused(env: Env) -> None:
    result = await set_up(env.runtime, env.guild, _thread(parent=None))

    assert result.outcome is SetupOutcome.UNSUPPORTED_CHANNEL
    env.save_guild.assert_not_awaited()


async def test_the_missing_permissions_of_a_thread_are_listed_against_what_a_thread_needs(env: Env) -> None:
    env.missing.return_value = ["send_messages_in_threads"]

    result = await set_up(env.runtime, env.guild, _in_thread(env))

    assert result.outcome is SetupOutcome.MISSING_PERMISSIONS
    assert "manage_channels" not in result.required
    text = setup_text(ENGLISH, result, "<#50>")
    assert "Send Messages in Threads" in text
    assert "Manage Channels" not in text


async def test_moving_the_chat_into_a_thread_of_the_same_channel_keeps_the_webhook(env: Env) -> None:
    connect(env.runtime, 1, PARENT_ID)  # the chat ran in the channel itself, with the webhook 101
    env.find_webhook.return_value = SimpleNamespace(id=101, token="token")

    result = await set_up(env.runtime, env.guild, _in_thread(env))

    assert result.moved is True
    assert env.deleted_webhooks == []  # the thread uses the webhook of the old chat: it must not be deleted
    assert env.runtime.registry.for_channel(PARENT_ID) is None


async def test_moving_from_a_thread_to_a_channel_forgets_the_thread(env: Env) -> None:
    await set_up(env.runtime, env.guild, _in_thread(env))
    env.get_guild.return_value = GuildRecord(1, 10, 100, "token", "abc", GuildStatus.ACTIVE, None, NOW, None)

    await set_up(env.runtime, env.guild, env.channel)

    config = env.runtime.registry.get(1)
    assert config is not None
    assert config.thread_id is None
    assert env.runtime.registry.for_parent(PARENT_ID) is None
    assert env.runtime.threads.state(1) == ThreadState()
    assert last_await(env.save_guild).args[-1] is None


async def test_a_channel_a_command_option_named_is_looked_up_as_the_real_thing(env: Env) -> None:
    stand_in = SimpleNamespace(id=THREAD_ID)
    real = _in_thread(env)
    env.guild.get_channel_or_thread.return_value = real

    assert await resolve_channel(env.guild, stand_in) is real
    assert await resolve_channel(env.guild, real) is real  # a real one stays as it is
    assert await resolve_channel(env.guild, None) is None
    assert await resolve_channel(env.guild, "no channel") == "no channel"

    env.guild.get_channel_or_thread.return_value = None
    env.guild.fetch_channel = AsyncMock(return_value=real)  # an archived thread is not cached
    assert await resolve_channel(env.guild, stand_in) is real

    env.guild.fetch_channel = AsyncMock(side_effect=_http(404, 10003, NotFound))
    assert await resolve_channel(env.guild, stand_in) is stand_in


async def test_the_setup_works_with_a_stand_in_for_the_thread(env: Env) -> None:
    env.guild.get_channel_or_thread.return_value = _in_thread(env)

    assert (await set_up(env.runtime, env.guild, SimpleNamespace(id=THREAD_ID))).outcome is SetupOutcome.DONE


def test_the_note_about_a_locked_thread_is_part_of_the_answer_only_for_a_locked_one() -> None:
    plain = setup_text(ENGLISH, SetupResult(SetupOutcome.DONE, first_time=True), "<#1>")
    locked = setup_text(ENGLISH, SetupResult(SetupOutcome.DONE, first_time=True, thread_locked=True), "<#1>")

    assert locked.startswith(plain)
    assert "locked" in locked.removeprefix(plain)


#
#                                       THE LISTENERS AND THE PIPELINE
#


# noinspection PyUnresolvedReferences
@pytest.fixture
def cog(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    monkeypatch.setattr(lifecycle_module, "init_runtime", lambda client: runtime)
    cog: Any = GlobalChatLifecycle(MagicMock())
    cog.mark_broken = AsyncMock()
    monkeypatch.setattr(lifecycle_module, "mark_broken", cog.mark_broken)
    return cog


async def test_a_thread_that_was_archived_locked_or_opened_is_noted(cog: Any) -> None:
    connect(cog.runtime, 1, THREAD_ID, parent=PARENT_ID)

    await cog.on_raw_thread_update(SimpleNamespace(thread_id=THREAD_ID, data={"thread_metadata": {"locked": True}}))

    assert cog.runtime.registry.get(1).receives is False


async def test_a_deleted_thread_breaks_the_chat_that_ran_in_it_and_no_other(cog: Any) -> None:
    connect(cog.runtime, 1, THREAD_ID, parent=PARENT_ID)
    connect(cog.runtime, 2, 20)

    await cog.on_raw_thread_delete(SimpleNamespace(thread_id=777))
    await cog.on_raw_thread_delete(SimpleNamespace(thread_id=20))  # the channel of server 2 is no thread
    cog.mark_broken.assert_not_awaited()

    await cog.on_raw_thread_delete(SimpleNamespace(thread_id=THREAD_ID))
    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "thread_deleted")


async def test_deleting_the_channel_of_a_thread_breaks_its_chat(cog: Any) -> None:
    connect(cog.runtime, 1, THREAD_ID, parent=PARENT_ID)

    await cog.on_guild_channel_delete(MagicMock(id=PARENT_ID))

    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "channel_deleted")


@pytest.mark.parametrize("kind", [TextChannel, ForumChannel])
async def test_a_changed_webhook_of_the_channel_of_a_thread_is_checked_there(cog: Any, kind: type) -> None:
    connect(cog.runtime, 1, THREAD_ID, parent=PARENT_ID)  # its webhook has the ID 101
    parent = MagicMock(spec=kind)
    parent.id = PARENT_ID
    parent.webhooks = AsyncMock(return_value=[SimpleNamespace(id=555)])

    await cog.on_webhooks_update(parent)

    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "webhook_deleted")


async def test_a_thread_whose_chat_is_locked_leaves_its_messages_alone_and_is_left_out_of_what_is_sent() -> None:
    world = World()
    try:
        world.registry.set_thread_locked(2, True)
        locked_author = make_message(channel_id=20)

        await _handle(world, locked_author)

        assert world.sender.delivered == []  # nothing is sent from a paused chat
        locked_author.delete.assert_not_awaited()  # and the message stays in the thread

        world.registry.set_thread_locked(2, False)
        world.registry.set_thread_locked(3, True)
        await _handle(world, make_message(channel_id=10, message_id=2))

        assert sorted(entry.guild_id for entry in world.sender.delivered) == [1, 2]  # the locked thread gets no copy
    finally:
        await world.queue.stop()


# noinspection PyUnresolvedReferences
async def test_the_runtime_reads_the_threads_at_the_start_and_forgets_them_when_a_server_leaves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from features.global_chat.runtime import GlobalChatRuntime

    runtime = GlobalChatRuntime(MagicMock())
    for name in ("registry", "verification", "preferences", "experience", "threads", "rules"):
        monkeypatch.setattr(getattr(runtime, name), "load", AsyncMock())
    monkeypatch.setattr(runtime.stats, "refresh_many", AsyncMock())
    monkeypatch.setattr(runtime.store, "start", MagicMock())
    monkeypatch.setattr(runtime.queue, "start", MagicMock())
    monkeypatch.setattr(runtime.notifier, "start", MagicMock())
    monkeypatch.setattr(runtime.pipeline, "resume_pending", AsyncMock(return_value=0))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))

    await runtime.start()
    runtime.threads.update(1, archived=True, locked=False)
    runtime.server_disconnected(1)

    runtime.threads.load.assert_awaited_once()  # type: ignore[attr-defined]
    assert runtime.threads.state(1) == ThreadState()
    await runtime.stop()
