from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException, StageChannel, TextChannel, Thread

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from features.global_chat.common.ids import utc_now
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, ToggleOutcome, remove, reopen_due, set_open, set_up
from features.misc.builder.webhook import WEBHOOK_LIMIT_ERROR_CODE
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import NOW, connect, make_runtime


class Env:
    """The world `set_up` works in: a server, a channel, and the parts that talk to Discord and the database."""

    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime = make_runtime()
        self.guild = MagicMock(id=1)
        self.channel = MagicMock(spec=TextChannel)
        self.channel.id = 10
        self.webhook = SimpleNamespace(id=100, token="token")
        self.deleted_webhooks: list[tuple[int, str]] = []

        self.find_webhook = AsyncMock(return_value=self.webhook)
        self.ensure_invite = AsyncMock(return_value="abc")
        self.save_guild = AsyncMock()
        self.webhook_avatar = AsyncMock(return_value=None)
        self.get_guild = AsyncMock(return_value=GuildRecord(1, 10, 100, "token", "abc", GuildStatus.ACTIVE, None, NOW))
        self.missing = MagicMock(return_value=[])

        monkeypatch.setattr(setup_service, "find_or_create_chat_webhook", self.find_webhook)
        monkeypatch.setattr(setup_service, "ensure_invite", self.ensure_invite)
        monkeypatch.setattr(setup_service, "save_guild", self.save_guild)
        monkeypatch.setattr(setup_service, "get_guild_webhook_avatar", self.webhook_avatar)
        monkeypatch.setattr(setup_service, "get_guild", self.get_guild)
        monkeypatch.setattr(setup_service, "get_guild_language", AsyncMock(return_value=SupportedLanguage.GERMAN))
        monkeypatch.setattr(setup_service, "missing_permissions", self.missing)
        monkeypatch.setattr(setup_service, "delete_guild", AsyncMock())
        monkeypatch.setattr(setup_service, "record_departure", AsyncMock())
        monkeypatch.setattr(setup_service, "set_guild_status", AsyncMock())

        def partial(webhook_id: int, token: str, **_: Any) -> SimpleNamespace:
            async def delete(**_: Any) -> None:
                self.deleted_webhooks.append((webhook_id, token))

            return SimpleNamespace(delete=delete)

        monkeypatch.setattr(setup_service, "Webhook", SimpleNamespace(partial=partial))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(monkeypatch)


async def test_a_channel_that_is_no_chat_channel_is_refused(env: Env) -> None:
    result = await set_up(env.runtime, env.guild, MagicMock(spec=Thread))

    assert result.outcome is SetupOutcome.UNSUPPORTED_CHANNEL
    env.save_guild.assert_not_awaited()


async def test_missing_permissions_are_listed_and_nothing_is_changed(env: Env) -> None:
    env.missing.return_value = ["manage_webhooks", "manage_messages"]

    result = await set_up(env.runtime, env.guild, env.channel)

    assert (result.outcome, result.missing) == (SetupOutcome.MISSING_PERMISSIONS, ("manage_webhooks", "manage_messages"))
    env.find_webhook.assert_not_awaited()
    env.save_guild.assert_not_awaited()


async def test_a_server_that_may_not_join_is_told_why(env: Env) -> None:
    allowed, refusing = AsyncMock(return_value=None), AsyncMock(return_value="the server is banned")
    env.runtime.setup_blockers.extend([allowed, refusing])

    result = await set_up(env.runtime, env.guild, env.channel)

    assert (result.outcome, result.reason) == (SetupOutcome.BLOCKED, "the server is banned")
    env.find_webhook.assert_not_awaited()


async def test_a_webhook_the_bot_may_not_manage_is_reported(env: Env) -> None:
    env.find_webhook.side_effect = Forbidden(SimpleNamespace(status=403, reason="x"), "no")

    assert (await set_up(env.runtime, env.guild, env.channel)).outcome is SetupOutcome.WEBHOOK_FORBIDDEN


async def test_a_channel_with_too_many_webhooks_is_reported_and_any_other_failure_is_raised(env: Env) -> None:
    env.find_webhook.side_effect = HTTPException(SimpleNamespace(status=400, reason="x"), {"code": WEBHOOK_LIMIT_ERROR_CODE})
    assert (await set_up(env.runtime, env.guild, env.channel)).outcome is SetupOutcome.WEBHOOK_LIMIT

    env.find_webhook.side_effect = HTTPException(SimpleNamespace(status=500, reason="x"), {"code": 0})
    with pytest.raises(HTTPException):
        await set_up(env.runtime, env.guild, env.channel)


async def test_a_new_server_is_stored_registered_and_counted(env: Env) -> None:
    result = await set_up(env.runtime, env.guild, env.channel)

    assert (result.outcome, result.first_time, result.moved) == (SetupOutcome.DONE, True, False)
    assert last_await(env.save_guild).args == (1, 10, 100, "token", "abc", None)
    config = env.runtime.registry.get(1)
    assert config is not None
    assert (config.channel_id, config.language) == (10, SupportedLanguage.GERMAN)
    assert result.config == config
    env.runtime.queue.revive.assert_called_once_with(1)
    env.runtime.stats.refresh.assert_called_once_with(env.guild)
    env.runtime.stats.load_description.assert_awaited_once_with(1)
    assert env.deleted_webhooks == []


async def test_running_the_setup_again_in_the_same_channel_repairs_it_and_keeps_the_webhook(env: Env) -> None:
    connect(env.runtime, 1, 10, invite="old")

    result = await set_up(env.runtime, env.guild, env.channel)

    assert (result.first_time, result.moved) == (False, False)
    assert last_await(env.ensure_invite).args[2] == "old"  # the stored invite is checked, not replaced blindly
    assert env.deleted_webhooks == []


async def test_moving_the_chat_deletes_the_old_webhook_and_frees_the_old_channel(env: Env) -> None:
    connect(env.runtime, 1, 99)  # the chat ran in channel 99 before

    result = await set_up(env.runtime, env.guild, env.channel)

    assert (result.first_time, result.moved) == (False, True)
    assert env.deleted_webhooks == [(101, "secret-token")]
    assert env.runtime.registry.for_channel(99) is None
    assert env.runtime.registry.for_channel(10) is not None


# noinspection PyUnresolvedReferences
async def test_the_old_webhook_is_deleted_only_when_the_chat_is_registered_in_its_new_channel(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Discord reports the deletion (`on_webhooks_update`): if the old channel were still connected by then, that report
    would break the server although the chat just moved."""
    connect(env.runtime, 1, 99)
    registered_then: list[tuple[bool, bool]] = []

    async def delete(**_: Any) -> None:
        registered_then.append(
            (env.runtime.registry.for_channel(99) is None, env.runtime.registry.for_channel(10) is not None)
        )

    monkeypatch.setattr(setup_service, "Webhook", SimpleNamespace(partial=lambda *_, **__: SimpleNamespace(delete=delete)))

    await set_up(env.runtime, env.guild, env.channel)

    assert registered_then == [(True, True)]  # the old channel was gone and the new one there, when the webhook was deleted
    env.save_guild.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_an_old_webhook_that_cannot_be_deleted_does_not_stop_the_move(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(env.runtime, 1, 99)

    async def refuse(**_: Any) -> None:
        raise Forbidden(SimpleNamespace(status=403, reason="x"), "no")

    monkeypatch.setattr(setup_service, "Webhook", SimpleNamespace(partial=lambda *_, **__: SimpleNamespace(delete=refuse)))

    assert (await set_up(env.runtime, env.guild, env.channel)).moved is True


async def test_a_stage_channel_works_like_any_other(env: Env) -> None:
    stage = MagicMock(spec=StageChannel)
    stage.id = 11

    assert (await set_up(env.runtime, env.guild, stage)).outcome is SetupOutcome.DONE


async def test_removing_a_server_deletes_everything_about_it(env: Env) -> None:
    connect(env.runtime, 1, 10)

    assert await remove(env.runtime, 1) is True

    assert env.runtime.registry.get(1) is None
    env.runtime.queue.forget.assert_called_once_with(1)
    env.runtime.stats.forget.assert_called_once_with(1)
    setup_service.delete_guild.assert_awaited_once_with(1)  # type: ignore[attr-defined]
    setup_service.record_departure.assert_awaited_once_with(1)  # type: ignore[attr-defined]  # (remembered for when it comes back)
    assert env.deleted_webhooks == [(101, "secret-token")]


async def test_removing_a_server_that_is_not_connected_does_nothing(env: Env) -> None:
    assert await remove(env.runtime, 1) is False

    setup_service.delete_guild.assert_not_awaited()  # type: ignore[attr-defined]
    setup_service.record_departure.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("status", "opened", "outcome", "stored"),
    [
        (GuildStatus.ACTIVE, False, ToggleOutcome.CHANGED, GuildStatus.CLOSED),
        (GuildStatus.CLOSED, True, ToggleOutcome.CHANGED, GuildStatus.ACTIVE),
        (GuildStatus.ACTIVE, True, ToggleOutcome.UNCHANGED, None),
        (GuildStatus.CLOSED, False, ToggleOutcome.UNCHANGED, None),
        (GuildStatus.BROKEN, True, ToggleOutcome.BROKEN, None),
        (GuildStatus.BROKEN, False, ToggleOutcome.BROKEN, None),
    ],
)
async def test_opening_and_closing_changes_only_what_is_not_so_already(
    env: Env, status: GuildStatus, opened: bool, outcome: ToggleOutcome, stored: GuildStatus | None
) -> None:
    connect(env.runtime, 1, 10, status=status)

    result, config = await set_open(env.runtime, 1, opened=opened)

    assert result is outcome
    assert config is not None
    if stored is None:
        setup_service.set_guild_status.assert_not_awaited()  # type: ignore[attr-defined]
        assert env.runtime.registry.get(1) == config
    else:
        closing = {"closed_until": None, "closed_reason": None} if stored is GuildStatus.CLOSED else {}
        setup_service.set_guild_status.assert_awaited_once_with(1, stored, **closing)  # type: ignore[attr-defined]
        assert config.status is stored
        assert env.runtime.registry.get(1) == config


async def test_a_server_that_is_not_connected_can_neither_be_opened_nor_closed(env: Env) -> None:
    assert await set_open(env.runtime, 1, opened=True) == (ToggleOutcome.NOT_CONNECTED, None)


#
#                                       CLOSING FOR A WHILE
#

UNTIL = NOW + timedelta(hours=2)
LATER = NOW + timedelta(days=1)


def _closed(env: Env, *, until: datetime | None = None, reason: str | None = None) -> None:
    connect(env.runtime, 1, 10)
    env.runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=until, closed_reason=reason)


async def test_a_chat_is_closed_for_a_while_and_with_a_reason(env: Env) -> None:
    connect(env.runtime, 1, 10)

    result, config = await set_open(env.runtime, 1, opened=False, until=UNTIL, reason="Maintenance")

    assert result is ToggleOutcome.CHANGED
    assert config is not None
    assert (config.status, config.closed_until, config.closed_reason) == (GuildStatus.CLOSED, UNTIL, "Maintenance")
    assert env.runtime.registry.get(1) == config
    setup_service.set_guild_status.assert_awaited_once_with(  # type: ignore[attr-defined]
        1, GuildStatus.CLOSED, closed_until=UNTIL, closed_reason="Maintenance"
    )


@pytest.mark.parametrize(
    ("until", "reason", "expected_until", "expected_reason"),
    [
        (LATER, None, LATER, "Old reason"),  # what is not given stays as it was
        (None, "New reason", UNTIL, "New reason"),
        (LATER, "New reason", LATER, "New reason"),
    ],
)
async def test_a_chat_that_is_closed_already_gets_the_new_time_and_reason(
    env: Env, until: datetime | None, reason: str | None, expected_until: datetime, expected_reason: str
) -> None:
    _closed(env, until=UNTIL, reason="Old reason")

    result, config = await set_open(env.runtime, 1, opened=False, until=until, reason=reason)

    assert result is ToggleOutcome.UPDATED
    assert config is not None
    assert (config.closed_until, config.closed_reason) == (expected_until, expected_reason)
    setup_service.set_guild_status.assert_awaited_once_with(  # type: ignore[attr-defined]
        1, GuildStatus.CLOSED, closed_until=expected_until, closed_reason=expected_reason
    )


async def test_closing_a_chat_that_is_closed_without_anything_new_changes_nothing(env: Env) -> None:
    _closed(env, until=UNTIL, reason="Old reason")

    result, config = await set_open(env.runtime, 1, opened=False)

    assert result is ToggleOutcome.UNCHANGED
    assert config is not None
    assert (config.closed_until, config.closed_reason) == (UNTIL, "Old reason")
    setup_service.set_guild_status.assert_not_awaited()  # type: ignore[attr-defined]


async def test_opening_a_closed_chat_at_a_time_keeps_it_closed_until_then(env: Env) -> None:
    _closed(env, reason="Maintenance")

    result, config = await set_open(env.runtime, 1, opened=True, until=UNTIL)

    assert result is ToggleOutcome.SCHEDULED
    assert config is not None
    assert (config.status, config.closed_until, config.closed_reason) == (GuildStatus.CLOSED, UNTIL, "Maintenance")
    setup_service.set_guild_status.assert_awaited_once_with(  # type: ignore[attr-defined]
        1, GuildStatus.CLOSED, closed_until=UNTIL, closed_reason="Maintenance"
    )

    again, config = await set_open(env.runtime, 1, opened=True, until=LATER, reason="Longer than planned")
    assert again is ToggleOutcome.SCHEDULED
    assert config is not None
    assert (config.closed_until, config.closed_reason) == (LATER, "Longer than planned")


async def test_opening_a_chat_that_is_open_already_has_nothing_to_schedule(env: Env) -> None:
    connect(env.runtime, 1, 10)

    result, config = await set_open(env.runtime, 1, opened=True, until=UNTIL, reason="Why")

    assert result is ToggleOutcome.UNCHANGED
    assert config is not None
    assert config.status is GuildStatus.ACTIVE
    setup_service.set_guild_status.assert_not_awaited()  # type: ignore[attr-defined]


async def test_opening_a_closed_chat_forgets_when_it_would_have_opened_and_why_it_was_closed(env: Env) -> None:
    _closed(env, until=UNTIL, reason="Maintenance")

    result, config = await set_open(env.runtime, 1, opened=True)

    assert result is ToggleOutcome.CHANGED
    assert config is not None
    assert (config.status, config.closed_until, config.closed_reason) == (GuildStatus.ACTIVE, None, None)
    setup_service.set_guild_status.assert_awaited_once_with(1, GuildStatus.ACTIVE)  # type: ignore[attr-defined]


#
#                                       OPENING BY ITSELF
#


# noinspection PyUnresolvedReferences
@pytest.fixture
def notices(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    posted = AsyncMock()
    monkeypatch.setattr(setup_service, "announce_unlock", posted)
    return posted


async def test_a_chat_whose_time_has_come_opens_by_itself_and_tells_its_channel(env: Env, notices: AsyncMock) -> None:
    connect(env.runtime, 1, 10, language=SupportedLanguage.ENGLISH)
    connect(env.runtime, 2, 20)
    connect(env.runtime, 3, 30)
    connect(env.runtime, 4, 40)
    env.runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=UNTIL, closed_reason="Maintenance")  # due
    env.runtime.registry.set_status(2, GuildStatus.CLOSED, closed_until=LATER)  # not yet
    env.runtime.registry.set_status(3, GuildStatus.CLOSED)  # until the admins open it
    # server 4 is open

    assert await reopen_due(env.runtime, now=UNTIL) == 1

    assert [env.runtime.registry.get(guild_id).status for guild_id in (1, 2, 3, 4)] == [
        GuildStatus.ACTIVE,
        GuildStatus.CLOSED,
        GuildStatus.CLOSED,
        GuildStatus.ACTIVE,
    ]
    setup_service.set_guild_status.assert_awaited_once_with(1, GuildStatus.ACTIVE)  # type: ignore[attr-defined]
    notices.assert_awaited_once()
    assert notices.await_args.args[1].guild_id == 1  # type: ignore[union-attr]
    assert notices.await_args.args[2:] == (None, None)  # type: ignore[union-attr]  # (nobody lifted it, nobody gave a reason)


@pytest.mark.usefixtures("notices")
async def test_the_time_is_taken_from_the_clock_when_none_is_given(env: Env) -> None:
    _closed(env, until=utc_now() - timedelta(seconds=1))

    assert await reopen_due(env.runtime) == 1

    assert env.runtime.registry.get(1).status is GuildStatus.ACTIVE


async def test_a_server_that_is_gone_while_the_chats_open_gets_no_notice(env: Env, notices: AsyncMock) -> None:
    for guild_id in (1, 2):
        connect(env.runtime, guild_id, guild_id * 10)
        env.runtime.registry.set_status(guild_id, GuildStatus.CLOSED, closed_until=UNTIL)

    async def gone(*_: Any, **__: Any) -> None:
        env.runtime.registry.remove(2)  # the second server leaves while the first is told

    notices.side_effect = gone

    assert await reopen_due(env.runtime, now=UNTIL) == 2

    notices.assert_awaited_once()  # (the second one is not connected any more)


# noinspection PyUnresolvedReferences
@pytest.fixture
def unpinned(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    unpinning = AsyncMock()
    monkeypatch.setattr(setup_service, "unpin_lock_message", unpinning)
    return unpinning


async def test_the_lock_message_is_unpinned_when_the_chat_opens(env: Env, unpinned: AsyncMock) -> None:
    connect(env.runtime, 1, 10)
    closed = env.runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=UNTIL, closed_message_id=111)

    await set_open(env.runtime, 1, opened=True)

    unpinned.assert_awaited_once_with(env.runtime.client, closed)
    assert env.runtime.registry.get(1).closed_message_id is None


async def test_the_lock_message_stays_while_the_chat_stays_closed_and_is_kept_for_the_next_one(
    env: Env, unpinned: AsyncMock
) -> None:
    connect(env.runtime, 1, 10)
    env.runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=UNTIL, closed_message_id=111)

    for outcome, kwargs in (
        (ToggleOutcome.UPDATED, {"opened": False, "reason": "New"}),
        (ToggleOutcome.SCHEDULED, {"opened": True, "until": LATER}),
    ):
        result, config = await set_open(env.runtime, 1, **kwargs)  # type: ignore[arg-type]
        assert result is outcome
        assert config is not None
        assert config.closed_message_id == 111  # (replaced when the new message is pinned)

    unpinned.assert_not_awaited()


async def test_setting_a_closed_chat_up_again_unpins_its_lock_message(env: Env, unpinned: AsyncMock) -> None:
    connect(env.runtime, 1, 10)
    closed = env.runtime.registry.set_status(1, GuildStatus.CLOSED, closed_message_id=111)

    await set_up(env.runtime, env.guild, env.channel)

    unpinned.assert_awaited_once_with(env.runtime.client, closed)
