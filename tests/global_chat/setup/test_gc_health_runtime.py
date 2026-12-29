import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException
from discord.abc import Messageable

from core.enums.global_chat import DeliveryStatus, GuildStatus, MessageDesign, QueuePriority
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat import runtime as runtime_module
from features.global_chat.config import CLOSURE_CHECK_INTERVAL_SECONDS
from features.global_chat.delivery.jobs import DeliveryAction, DeliveryJob, JobOutcome
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.message_flow.model import InviteCard, LinkCard
from features.global_chat.runtime import GlobalChatRuntime, get_runtime, init_runtime
from features.global_chat.setup import health
from features.global_chat.setup.health import mark_broken, notify_admins, reason_text
from tests.global_chat.queue_support import last_await, pinged
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN


def _forbidden() -> Forbidden:
    return Forbidden(SimpleNamespace(status=403, reason="x"), "no")


def _http() -> HTTPException:
    return HTTPException(SimpleNamespace(status=500, reason="x"), "boom")


#
#                                       HEALTH
#


def test_the_reason_is_told_in_the_language_of_the_server_and_an_unknown_one_is_shown_as_it_is() -> None:
    config = connect(make_runtime(), language=GERMAN)

    assert reason_text(config, "channel_deleted") == translate(GERMAN, "global_chat.setup.health.reason.channel_deleted")
    assert "strange_thing" in reason_text(config, "strange_thing")


# noinspection PyUnresolvedReferences
def test_the_youtube_key_is_given_to_the_link_previews_and_without_one_the_api_is_not_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    monkeypatch.setattr(runtime_module, "YOUTUBE_API_KEY", "a-key")
    with_key = GlobalChatRuntime(client)
    monkeypatch.setattr(runtime_module, "YOUTUBE_API_KEY", "")
    without = GlobalChatRuntime(client)

    assert with_key.links._youtube_key == "a-key" and with_key.links._youtube is not None
    assert with_key.links._raw_embeds is not None  # (for the previews that Discord builds from components)
    assert without.links._youtube_key == "" and without.links._youtube is None


async def test_the_admins_are_told_in_the_chat_channel_if_the_bot_can_still_write_there() -> None:
    runtime = make_runtime()
    config = connect(runtime, language=GERMAN)
    channel = MagicMock(spec=Messageable)
    channel.send = AsyncMock()
    runtime.client.get_channel.return_value = channel

    assert await notify_admins(runtime.client, config, "webhook_deleted") is True

    text = last_await(channel.send).args[0]
    assert text == translate(
        GERMAN,
        "global_chat.setup.health.broken",
        reason=translate(GERMAN, "global_chat.setup.health.reason.webhook_deleted"),
    )
    assert pinged(channel.send) == {"parse": []}


async def test_a_reason_that_says_everyone_or_names_a_role_pings_nobody() -> None:
    runtime = make_runtime()
    config = connect(runtime)
    channel = MagicMock(spec=Messageable)
    channel.send = AsyncMock()
    runtime.client.get_channel.return_value = channel

    assert await notify_admins(runtime.client, config, "@everyone @here <@&5>") is True

    assert "@everyone @here <@&5>" in last_await(channel.send).args[0]  # (an unknown reason is shown as it is)
    assert pinged(channel.send) == {"parse": []}


@pytest.mark.parametrize("channel", [None, "not a channel"])
async def test_the_owner_is_told_when_there_is_no_channel_to_write_in(channel: object) -> None:
    runtime = make_runtime()
    config = connect(runtime)
    runtime.client.get_channel.return_value = channel
    owner = MagicMock()
    owner.send = AsyncMock()
    runtime.client.get_guild.return_value = SimpleNamespace(owner=owner, owner_id=7)

    assert await notify_admins(runtime.client, config, "forbidden") is True

    owner.send.assert_awaited_once()
    assert pinged(owner.send) == {"parse": []}


async def test_the_owner_is_told_when_the_bot_may_not_write_in_the_channel_any_more() -> None:
    runtime = make_runtime()
    config = connect(runtime)
    channel = MagicMock(spec=Messageable)
    channel.send = AsyncMock(side_effect=_forbidden())
    runtime.client.get_channel.return_value = channel
    owner = MagicMock()
    owner.send = AsyncMock()
    runtime.client.get_guild.return_value = SimpleNamespace(owner=owner, owner_id=7)

    assert await notify_admins(runtime.client, config, "forbidden") is True


async def test_an_owner_that_is_not_cached_is_fetched() -> None:
    runtime = make_runtime()
    config = connect(runtime)
    runtime.client.get_channel.return_value = None
    owner = MagicMock()
    owner.send = AsyncMock()
    runtime.client.get_guild.return_value = SimpleNamespace(owner=None, owner_id=7)
    runtime.client.fetch_user = AsyncMock(return_value=owner)

    assert await notify_admins(runtime.client, config, "forbidden") is True

    runtime.client.fetch_user.assert_awaited_once_with(7)
    assert pinged(owner.send) == {"parse": []}


@pytest.mark.parametrize(
    "guild",
    [
        None,
        SimpleNamespace(owner=None, owner_id=None),
        SimpleNamespace(owner=MagicMock(send=AsyncMock(side_effect=_forbidden())), owner_id=1),
    ],
)
async def test_nobody_is_told_when_there_is_nobody_to_tell(guild: object) -> None:
    runtime = make_runtime()
    config = connect(runtime)
    runtime.client.get_channel.return_value = None
    runtime.client.get_guild.return_value = guild

    assert await notify_admins(runtime.client, config, "forbidden") is False


# noinspection PyUnresolvedReferences
async def test_a_server_that_stopped_is_marked_broken_everywhere_and_its_admins_are_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = make_runtime()
    connect(runtime, 1, 10)
    store, notify = AsyncMock(), AsyncMock(return_value=True)
    monkeypatch.setattr(health, "set_guild_status", store)
    monkeypatch.setattr(health, "notify_admins", notify)

    assert await mark_broken(runtime, 1, "channel_deleted") is True

    config = runtime.registry.get(1)
    assert config is not None
    assert config.status is GuildStatus.BROKEN
    assert runtime.registry.active() == ()
    runtime.queue.forget.assert_called_once_with(1)
    store.assert_awaited_once_with(1, GuildStatus.BROKEN, "channel_deleted")
    assert last_await(notify).args[2] == "channel_deleted"


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("connected", [False, True])
async def test_a_server_is_only_marked_broken_once(monkeypatch: pytest.MonkeyPatch, connected: bool) -> None:
    runtime = make_runtime()
    if connected:
        connect(runtime, 1, 10, status=GuildStatus.BROKEN)
    store = AsyncMock()
    monkeypatch.setattr(health, "set_guild_status", store)

    assert await mark_broken(runtime, 1, "channel_deleted") is False

    store.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_database_that_fails_does_not_keep_the_admins_from_being_told(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = make_runtime()
    connect(runtime, 1, 10)
    notify = AsyncMock()
    monkeypatch.setattr(health, "set_guild_status", AsyncMock(side_effect=ConnectionError("down")))
    monkeypatch.setattr(health, "notify_admins", notify)

    with caplog.at_level(logging.ERROR, logger="discord"):
        assert await mark_broken(runtime, 1, "forbidden") is True

    assert "could not store" in caplog.text
    notify.assert_awaited_once()


async def test_a_failure_to_tell_somebody_is_logged_as_information(caplog: pytest.LogCaptureFixture) -> None:
    runtime = make_runtime()
    config = connect(runtime)
    runtime.client.get_channel.return_value = None
    owner = MagicMock()
    owner.send = AsyncMock(side_effect=_http())
    runtime.client.get_guild.return_value = SimpleNamespace(owner=owner, owner_id=1)

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await notify_admins(runtime.client, config, "forbidden") is False

    assert "Could not tell the owner" in caplog.text


#
#                                       RUNTIME
#


# noinspection PyUnresolvedReferences
async def test_starting_loads_the_servers_counts_them_and_starts_the_workers_once(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    connect(runtime, 1, 10)
    monkeypatch.setattr(runtime.registry, "load", load := AsyncMock())
    monkeypatch.setattr(runtime.verification, "load", verification_load := AsyncMock())
    monkeypatch.setattr(runtime.rules, "load", rules_load := AsyncMock())
    monkeypatch.setattr(runtime.preferences, "load", preferences_load := AsyncMock())
    monkeypatch.setattr(runtime.experience, "load", experience_load := AsyncMock())
    counted: list[list[int]] = []

    async def refresh_many(guild_ids: object, **kwargs: object) -> None:
        counted.append(list(guild_ids))  # type: ignore[call-overload]
        assert kwargs == {"spread_seconds": 0}

    monkeypatch.setattr(runtime.stats, "refresh_many", refresh_many)
    asked: list[list[int]] = []

    async def load_descriptions(guild_ids: object) -> None:
        asked.append(list(guild_ids))  # type: ignore[call-overload]

    monkeypatch.setattr(runtime.stats, "load_descriptions", load_descriptions)
    monkeypatch.setattr(runtime.store, "start", store_start := MagicMock())
    monkeypatch.setattr(runtime.queue, "start", queue_start := MagicMock())
    monkeypatch.setattr(runtime.pipeline, "resume_pending", resume := AsyncMock(return_value=2))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))

    await runtime.start()
    await runtime.start()  # the bot may become ready again after a reconnect

    load.assert_awaited_once()
    verification_load.assert_awaited_once()
    rules_load.assert_awaited_once()
    preferences_load.assert_awaited_once()
    experience_load.assert_awaited_once()
    assert counted == [[1]]
    store_start.assert_called_once_with()
    queue_start.assert_called_once_with()
    resume.assert_awaited_once()
    assert runtime.started is True
    descriptions = runtime._description_task
    assert descriptions is not None
    await descriptions
    assert asked == [[1]]
    await runtime.stop()
    assert runtime.started is False


async def test_stopping_stops_the_queue_and_writes_what_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    monkeypatch.setattr(runtime.verification, "close", close := AsyncMock())
    monkeypatch.setattr(runtime.queue, "stop", queue_stop := AsyncMock())
    monkeypatch.setattr(runtime.store, "stop", store_stop := AsyncMock())

    await runtime.stop()  # it was never started: no task to stop

    close.assert_awaited_once()
    queue_stop.assert_awaited_once()
    store_stop.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_the_statistics_are_counted_again_every_interval_and_a_failure_does_not_stop_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    connect(runtime, 1, 10)
    rounds = AsyncMock(side_effect=[RuntimeError("down"), None])
    monkeypatch.setattr(runtime.stats, "refresh_many", rounds)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError]))

    with caplog.at_level(logging.ERROR, logger="discord"), pytest.raises(asyncio.CancelledError):
        await runtime._refresh_stats()

    assert rounds.await_count == 2
    assert "could not refresh" in caplog.text


async def test_descriptions_that_cannot_be_loaded_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    monkeypatch.setattr(runtime.stats, "load_descriptions", AsyncMock(side_effect=RuntimeError("down")))

    with caplog.at_level(logging.ERROR, logger="discord"):
        await runtime._load_descriptions()

    assert "could not load the server descriptions" in caplog.text


def test_the_result_of_a_send_is_stored_as_the_copy_of_the_message_on_that_server() -> None:
    runtime = GlobalChatRuntime(MagicMock())
    connect(runtime, 1, 10)

    job = DeliveryJob(1, 42, DeliveryAction.SEND, QueuePriority.USER_MESSAGE)
    runtime._store_result(job, JobOutcome(DeliveryStatus.SENT, 900))
    runtime._store_result(
        DeliveryJob(2, 42, DeliveryAction.SEND, QueuePriority.USER_MESSAGE), JobOutcome(DeliveryStatus.FAILED)
    )
    runtime._store_result(
        DeliveryJob(1, 42, DeliveryAction.EDIT, QueuePriority.USER_MESSAGE), JobOutcome(DeliveryStatus.SENT)
    )

    sent, failed = runtime.store._deliveries
    assert (sent.message_id, sent.guild_id, sent.channel_id, sent.webhook_message_id) == (42, 1, 10, 900)
    assert sent.status is DeliveryStatus.SENT
    assert sent.sent_at is not None
    assert (failed.guild_id, failed.channel_id, failed.webhook_message_id, failed.sent_at) == (2, 0, None, None)


@pytest.mark.parametrize(
    ("payload", "stored"),
    [
        (OutgoingMessage(design=MessageDesign.CONTAINER, status_avatar=True), (MessageDesign.CONTAINER, True)),
        (OutgoingMessage(design=MessageDesign.CLASSIC), (MessageDesign.CLASSIC, False)),
        (OutgoingMessage(), (MessageDesign.CLASSIC, False)),  # (a notice that is no design is a plain embed or text)
        (None, (MessageDesign.CLASSIC, False)),
    ],
)
def test_a_copy_is_stored_with_the_design_it_was_sent_in(payload: Any, stored: tuple[MessageDesign, bool]) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    connect(runtime, 1, 10)

    job = DeliveryJob(1, 42, DeliveryAction.SEND, QueuePriority.USER_MESSAGE, payload)
    runtime._store_result(job, JobOutcome(DeliveryStatus.SENT, 900))

    (delivery,) = runtime.store._deliveries
    assert (delivery.design, delivery.status_avatar) == stored


# noinspection PyUnresolvedReferences
async def test_a_server_the_queue_lost_is_marked_broken_in_the_background(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    broken = AsyncMock()
    monkeypatch.setattr(runtime_module, "mark_broken", broken)

    runtime._target_gone(1, "forbidden")
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    broken.assert_awaited_once_with(runtime, 1, "forbidden")


def test_a_server_that_is_set_up_is_sent_to_and_counted_and_one_that_leaves_is_not() -> None:
    runtime = make_runtime()
    guild = MagicMock(id=1)

    runtime.server_connected(guild)
    runtime.server_disconnected(1)

    runtime.queue.revive.assert_called_once_with(1)
    runtime.stats.refresh.assert_called_once_with(guild)
    runtime.queue.forget.assert_called_once_with(1)
    runtime.stats.forget.assert_called_once_with(1)


def test_the_runtime_of_the_bot_is_created_once_and_asked_for_by_everybody() -> None:
    client = MagicMock()

    created = init_runtime(client)

    assert get_runtime() is created
    assert created.client is client


def test_asking_for_the_runtime_before_it_exists_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_module, "_runtime", None)

    with pytest.raises(RuntimeError, match="not loaded"):
        get_runtime()


# noinspection PyUnresolvedReferences
async def test_a_failure_to_resume_unfinished_messages_does_not_keep_the_chat_from_starting(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    monkeypatch.setattr(runtime.registry, "load", AsyncMock())
    monkeypatch.setattr(runtime.verification, "load", AsyncMock())
    monkeypatch.setattr(runtime.rules, "load", AsyncMock())
    monkeypatch.setattr(runtime.preferences, "load", AsyncMock())
    monkeypatch.setattr(runtime.experience, "load", AsyncMock())
    monkeypatch.setattr(runtime.stats, "refresh_many", AsyncMock())
    monkeypatch.setattr(runtime.store, "start", MagicMock())
    monkeypatch.setattr(runtime.queue, "start", MagicMock())
    monkeypatch.setattr(runtime.pipeline, "resume_pending", AsyncMock(side_effect=ConnectionError("down")))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))

    with caplog.at_level(logging.ERROR, logger="discord"):
        await runtime.start()

    assert "could not resume" in caplog.text
    assert runtime.started is True
    await runtime.stop()


async def test_the_media_and_cards_of_an_edited_text_are_those_of_its_links_and_invites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    link_card, invite_card = LinkCard("https://example.com", "Title"), InviteCard("https://discord.gg/a", "Server")
    monkeypatch.setattr(runtime.links, "previews", AsyncMock(return_value=(["https://cdn.example/a.png"], [link_card])))
    monkeypatch.setattr(runtime.invites, "cards_for", AsyncMock(return_value=(invite_card,)))

    assert await runtime._cards_for("some text", 5) == (("https://cdn.example/a.png",), (link_card, invite_card))


async def test_the_runtime_closes_the_network_session_of_the_link_previews(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    monkeypatch.setattr(runtime.links, "close", closing := AsyncMock())

    await runtime.stop()

    closing.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_the_channel_descriptions_are_written_again_every_interval_and_a_failure_does_not_stop_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    rounds = AsyncMock(side_effect=[RuntimeError("down"), 3])
    monkeypatch.setattr(runtime.topic, "refresh_all", rounds)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError]))

    with caplog.at_level(logging.ERROR, logger="discord"), pytest.raises(asyncio.CancelledError):
        await runtime._refresh_topics()

    assert rounds.await_count == 2
    assert "could not refresh the channel descriptions" in caplog.text


# noinspection PyUnresolvedReferences
async def test_the_chats_whose_time_has_come_are_opened_every_interval_and_a_failure_does_not_stop_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    rounds = AsyncMock(side_effect=[RuntimeError("down"), 1])
    monkeypatch.setattr(runtime_module, "reopen_due", rounds)
    pauses = AsyncMock(side_effect=[None, None, asyncio.CancelledError])
    monkeypatch.setattr(asyncio, "sleep", pauses)

    with caplog.at_level(logging.ERROR, logger="discord"), pytest.raises(asyncio.CancelledError):
        await runtime._reopen_closed()

    assert rounds.await_count == 2
    assert [call.args for call in rounds.await_args_list] == [(runtime,), (runtime,)]
    assert pauses.await_args_list[0].args == (CLOSURE_CHECK_INTERVAL_SECONDS,)
    assert "could not open the chats whose time has come" in caplog.text


async def test_experience_is_wired_to_the_messages_and_written_when_the_chat_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = GlobalChatRuntime(MagicMock())
    monkeypatch.setattr(runtime.experience, "stop", experience_stop := AsyncMock())

    assert runtime.pipeline._experience is runtime.experience and runtime.rebuilder._experience is runtime.experience
    assert runtime.actions.taken_down_listeners == [runtime.experience.revoke]

    await runtime.stop()

    experience_stop.assert_awaited_once_with()
