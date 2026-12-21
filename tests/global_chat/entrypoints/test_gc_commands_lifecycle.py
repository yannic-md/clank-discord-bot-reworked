from dataclasses import replace
from datetime import UTC, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import closure_text
from features.global_chat.channel.closure_confirm import OverwriteView, overwrite_text
from features.global_chat.common.permissions import SETUP_PERMISSIONS
from features.global_chat.config import CLOSURE_MAX_DAYS
from features.global_chat.entrypoints import lifecycle as lifecycle_module
from features.global_chat.entrypoints.commands import cog as cog_module
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.lifecycle import GlobalChatLifecycle
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult, ToggleOutcome
from features.global_chat.setup.setup_texts import permission_checklist, permission_name, setup_text
from tests.global_chat.command_support import patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
UNTIL = NOW + timedelta(hours=2)
LATER = NOW + timedelta(days=1)


#
#                                       TEXTS
#


def test_a_permission_is_shown_by_its_translated_name_or_a_readable_fallback() -> None:
    assert permission_name(GERMAN, "manage_webhooks") == "Webhooks verwalten"
    assert permission_name(ENGLISH, "some_new_permission") == "Some New Permission"


def test_the_checklist_marks_what_is_missing_and_what_is_granted() -> None:
    lines = permission_checklist(ENGLISH, ("manage_webhooks",)).splitlines()

    assert len(lines) == len(SETUP_PERMISSIONS)
    assert "- `❌` ~ Manage Webhooks" in lines
    assert "- `✅` ~ Send Messages" in lines


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_every_outcome_of_the_setup_has_a_text_in_both_languages(language: SupportedLanguage) -> None:
    channel = "<#10>"
    results = {
        SetupOutcome.UNSUPPORTED_CHANNEL: SetupResult(SetupOutcome.UNSUPPORTED_CHANNEL),
        SetupOutcome.MISSING_PERMISSIONS: SetupResult(SetupOutcome.MISSING_PERMISSIONS, missing=("manage_webhooks",)),
        SetupOutcome.BLOCKED: SetupResult(SetupOutcome.BLOCKED, reason="banned server"),
        SetupOutcome.WEBHOOK_FORBIDDEN: SetupResult(SetupOutcome.WEBHOOK_FORBIDDEN),
        SetupOutcome.WEBHOOK_LIMIT: SetupResult(SetupOutcome.WEBHOOK_LIMIT),
    }

    texts = [setup_text(language, result, channel) for result in results.values()]

    assert all(text and "global_chat." not in text for text in texts)  # a missing translation would show its key
    assert "banned server" in texts[2]
    assert "15" in texts[4]
    assert channel in texts[1]


@pytest.mark.parametrize(
    ("first_time", "moved", "kind"), [(True, False, "new"), (False, True, "moved"), (False, False, "repaired")]
)
def test_a_successful_setup_says_whether_the_chat_is_new_moved_or_repaired(first_time: bool, moved: bool, kind: str) -> None:
    result = SetupResult(SetupOutcome.DONE, first_time=first_time, moved=moved)

    assert setup_text(ENGLISH, result, "<#10>") == translate(ENGLISH, f"global_chat.setup.success.{kind}", channel="<#10>")


#
#                                       COMMANDS
#


def _interaction(guild_id: int = 1) -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock(id=guild_id)
    interaction.guild_id = guild_id
    interaction.channel = MagicMock(mention="<#current>")
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.client.get_channel = MagicMock()
    return interaction


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    return runtime


def _cog() -> GlobalChatCommands:
    return GlobalChatCommands(MagicMock())


# noinspection PyUnresolvedReferences
@pytest.mark.usefixtures("runtime")
async def test_the_setup_uses_the_channel_that_was_given_else_the_current_one_and_answers_in_the_server_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = SetupResult(SetupOutcome.DONE, first_time=True)
    set_up = AsyncMock(return_value=result)
    monkeypatch.setattr(setup_service, "set_up", set_up)
    given = MagicMock(mention="<#given>")

    interaction = _interaction()
    await GlobalChatCommands.setup_chat.callback(_cog(), interaction, given)  # type: ignore[arg-type]
    await GlobalChatCommands.setup_chat.callback(_cog(), interaction, None)  # type: ignore[arg-type]

    assert [call.args[2] for call in set_up.await_args_list] == [given, interaction.channel]
    first, second = interaction.followup.send.await_args_list
    assert first.args[0] == translate(GERMAN, "global_chat.setup.success.new", channel="<#given>")
    assert second.args[0] == translate(GERMAN, "global_chat.setup.success.new", channel="<#current>")
    assert first.kwargs["ephemeral"] is True
    assert interaction.response.defer.await_count == 2


# noinspection PyUnresolvedReferences
async def test_removing_the_server_says_whether_it_was_connected(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    removal = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(setup_service, "remove", removal)
    interaction = _interaction()

    await GlobalChatCommands.remove_chat.callback(_cog(), interaction)  # type: ignore[call-arg, arg-type]
    await GlobalChatCommands.remove_chat.callback(_cog(), interaction)  # type: ignore[call-arg, arg-type]

    done, nothing = (call.args[0] for call in interaction.followup.send.await_args_list)
    assert done == translate(GERMAN, "global_chat.setup.remove.success")
    assert nothing == translate(GERMAN, "global_chat.setup.remove.not_connected")
    removal.assert_awaited_with(runtime, 1)


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (ToggleOutcome.NOT_CONNECTED, "global_chat.setup.not_connected"),
        (ToggleOutcome.BROKEN, "global_chat.setup.broken"),
        (ToggleOutcome.UNCHANGED, "global_chat.setup.close.unchanged"),
    ],
)
@pytest.mark.usefixtures("runtime")
async def test_closing_a_chat_that_cannot_be_closed_only_tells_why(
    monkeypatch: pytest.MonkeyPatch, outcome: ToggleOutcome, expected: str
) -> None:
    monkeypatch.setattr(setup_service, "set_open", AsyncMock(return_value=(outcome, None)))
    interaction = _interaction()

    await GlobalChatCommands.close_chat.callback(_cog(), interaction)  # type: ignore[arg-type]

    assert last_await(interaction.response.send_message).args[0] == translate(GERMAN, expected)
    interaction.client.get_channel.assert_not_called()


@pytest.fixture
def announced(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The messages the commands post in the chat channel (what they say is tested with the messages themselves)."""
    lock, unlock = AsyncMock(), AsyncMock()
    patch_commands(monkeypatch, "announce_lock", lock)
    patch_commands(monkeypatch, "announce_unlock", unlock)
    return SimpleNamespace(lock=lock, unlock=unlock)


# noinspection PyUnresolvedReferences
async def test_closing_tells_the_admin_and_locks_the_chat_with_a_pinned_message(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace
) -> None:
    connect(runtime, 1, 10, language=ENGLISH)
    closed = runtime.registry.set_status(1, GuildStatus.CLOSED)
    toggle = AsyncMock(return_value=(ToggleOutcome.CHANGED, closed))
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    await GlobalChatCommands.close_chat.callback(_cog(), interaction)  # type: ignore[arg-type]

    assert last_await(interaction.response.send_message).args[0] == closure_text(GERMAN, "global_chat.setup.close.success")
    toggle.assert_awaited_once_with(runtime, 1, opened=False, until=None, reason=None)
    announced.lock.assert_awaited_once_with(interaction.client, runtime.registry, closed, interaction.user, None)
    announced.unlock.assert_not_awaited()


def _closed_copy(config: Any, **fields: Any) -> Any:
    """What `set_open` would answer for `config` after the chat was closed (the registry itself is left as it is)."""
    return replace(config, status=GuildStatus.CLOSED, **fields)


# noinspection PyUnresolvedReferences
async def test_closing_for_a_while_with_a_reason_tells_when_the_chat_opens_and_why(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace
) -> None:
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    config = connect(runtime, 1, 10, language=ENGLISH)
    closed = _closed_copy(config, closed_until=UNTIL, closed_reason="Maintenance")
    toggle = AsyncMock(return_value=(ToggleOutcome.CHANGED, closed))
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    await GlobalChatCommands.close_chat.callback(_cog(), interaction, "2h", "Maintenance")  # type: ignore[call-arg, arg-type]

    toggle.assert_awaited_once_with(runtime, 1, opened=False, until=UNTIL, reason="Maintenance")
    answer = last_await(interaction.response.send_message).args[0]
    assert answer == closure_text(GERMAN, "global_chat.setup.close.success_until", until=UNTIL, reason="Maintenance")
    assert "ist **geschlossen** mit der Begründung `Maintenance` und öffnet " in answer  # (in the sentence)
    assert "\n" not in answer
    assert f"<t:{int(UNTIL.replace(tzinfo=UTC).timestamp())}:R>" in answer
    announced.lock.assert_awaited_once_with(interaction.client, runtime.registry, closed, interaction.user, "Maintenance")


#
#                                       OVERWRITING A LOCK
#


def _pressed() -> MagicMock:
    press = MagicMock()
    press.response.defer = AsyncMock()
    press.response.edit_message = AsyncMock()
    press.edit_original_response = AsyncMock()
    return press


def _buttons(interaction: MagicMock) -> tuple[Any, Any]:
    view = last_await(interaction.response.send_message).kwargs["view"]
    assert isinstance(view, OverwriteView)
    overwrite, cancel = view.children
    return overwrite, cancel


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("opened", [False, True])
async def test_a_lock_that_exists_is_only_overwritten_after_the_admin_confirmed_it(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace, opened: bool
) -> None:
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    config = connect(runtime, 1, 10, language=ENGLISH)
    runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=LATER, closed_reason="Old reason")
    result = (
        ToggleOutcome.SCHEDULED if opened else ToggleOutcome.UPDATED,
        _closed_copy(config, closed_until=UNTIL, closed_reason="Old reason"),
    )
    toggle = AsyncMock(return_value=result)
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()
    command = GlobalChatCommands.open_chat if opened else GlobalChatCommands.close_chat

    await command.callback(_cog(), interaction, "2h")  # type: ignore[arg-type]

    question = last_await(interaction.response.send_message)
    assert question.args[0] == overwrite_text(GERMAN, until=UNTIL, reason=None)
    assert question.kwargs["ephemeral"] is True
    toggle.assert_not_awaited()  # nothing happens before the admin says yes
    announced.lock.assert_not_awaited()

    overwrite, _ = _buttons(interaction)
    press = _pressed()
    await overwrite.callback(press)

    toggle.assert_awaited_once_with(runtime, 1, opened=opened, until=UNTIL, reason=None)
    announced.lock.assert_awaited_once()
    shown = press.edit_original_response.await_args.kwargs
    assert shown["view"] is None
    assert shown["content"] == closure_text(
        GERMAN,
        "global_chat.setup.open.scheduled" if opened else "global_chat.setup.close.success_until",
        until=UNTIL,
        reason="Old reason",
    )


# noinspection PyUnresolvedReferences
@pytest.mark.usefixtures("announced")
async def test_the_question_shows_only_what_the_admin_entered(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    connect(runtime, 1, 10, language=ENGLISH)
    runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=LATER, closed_reason="Server move")

    reason_only, time_only = _interaction(), _interaction()
    await GlobalChatCommands.close_chat.callback(_cog(), reason_only, None, "Maintenance")  # type: ignore[call-arg, arg-type]
    await GlobalChatCommands.close_chat.callback(_cog(), time_only, "2h")  # type: ignore[arg-type]

    asked_reason = last_await(reason_only.response.send_message).args[0]
    asked_time = last_await(time_only.response.send_message).args[0]
    assert "`Maintenance`" in asked_reason
    assert "Dauer" not in asked_reason  # (nor the time of the lock that exists, nor its reason)
    assert "Server move" not in asked_reason
    assert f"<t:{int(UNTIL.replace(tzinfo=UTC).timestamp())}:R>" in asked_time
    assert "Begründung" not in asked_time


# noinspection PyUnresolvedReferences
async def test_cancelling_leaves_the_lock_as_it_is(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace
) -> None:
    connect(runtime, 1, 10, language=ENGLISH)
    runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=LATER, closed_reason="Old reason")
    toggle = AsyncMock()
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    await GlobalChatCommands.close_chat.callback(_cog(), interaction, None, "Maintenance")  # type: ignore[call-arg, arg-type]
    _, cancel = _buttons(interaction)
    press = _pressed()
    await cancel.callback(press)

    toggle.assert_not_awaited()
    announced.lock.assert_not_awaited()
    assert press.response.edit_message.await_args.kwargs == {
        "content": translate(GERMAN, "global_chat.setup.closure.confirm.cancelled"),
        "view": None,
    }


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("opened", "arguments"),
    [
        (False, ()),  # closing again with nothing new: nothing is replaced
        (True, ()),  # opening at once
        (True, (None, "The work is done")),  # opening with a reason only
    ],
)
@pytest.mark.usefixtures("announced")
async def test_what_does_not_replace_a_lock_is_done_without_asking(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, opened: bool, arguments: tuple[Any, ...]
) -> None:
    connect(runtime, 1, 10, language=ENGLISH)
    closed = runtime.registry.set_status(1, GuildStatus.CLOSED, closed_until=LATER, closed_reason="Old reason")
    outcome = ToggleOutcome.CHANGED if opened else ToggleOutcome.UNCHANGED
    toggle = AsyncMock(return_value=(outcome, closed))
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()
    command = GlobalChatCommands.open_chat if opened else GlobalChatCommands.close_chat

    await command.callback(_cog(), interaction, *arguments)  # type: ignore[arg-type]

    toggle.assert_awaited_once()
    assert "view" not in last_await(interaction.response.send_message).kwargs


# noinspection PyUnresolvedReferences
@pytest.mark.usefixtures("announced")
async def test_a_chat_that_is_open_is_closed_without_asking(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    config = connect(runtime, 1, 10, language=ENGLISH)
    closed = _closed_copy(config, closed_until=UNTIL)
    toggle = AsyncMock(return_value=(ToggleOutcome.CHANGED, closed))
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    await GlobalChatCommands.close_chat.callback(_cog(), interaction, "2h", "Maintenance")  # type: ignore[call-arg, arg-type]

    toggle.assert_awaited_once()
    assert "view" not in last_await(interaction.response.send_message).kwargs


# noinspection PyUnresolvedReferences
async def test_opening_tells_the_admin_and_the_channel_who_lifted_the_lock(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace
) -> None:
    config = connect(runtime, 1, 10, language=ENGLISH)
    toggle = AsyncMock(return_value=(ToggleOutcome.CHANGED, config))
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    await GlobalChatCommands.open_chat.callback(_cog(), interaction, None, "The work is done")  # type: ignore[call-arg, arg-type]

    toggle.assert_awaited_once_with(runtime, 1, opened=True, until=None, reason="The work is done")
    assert last_await(interaction.response.send_message).args[0] == closure_text(
        GERMAN, "global_chat.setup.open.success", reason="The work is done"
    )
    announced.unlock.assert_awaited_once_with(interaction.client, config, interaction.user, "The work is done")
    announced.lock.assert_not_awaited()


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("opened", "text", "problem"),
    [
        (False, "soon", "invalid_duration"),
        (False, "30", "invalid_duration"),
        (False, "0,5m", "too_soon"),
        (False, "400d", "too_far"),
        (True, "nonsense", "invalid_time"),
        (True, "0,5m", "too_soon"),
        (True, "400d", "too_far"),
    ],
)
@pytest.mark.usefixtures("runtime")
async def test_a_time_that_cannot_be_used_is_refused_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace, opened: bool, text: str, problem: str
) -> None:
    patch_commands(monkeypatch, "utc_now", lambda: NOW)
    toggle = AsyncMock()
    monkeypatch.setattr(setup_service, "set_open", toggle)
    interaction = _interaction()

    command = GlobalChatCommands.open_chat if opened else GlobalChatCommands.close_chat
    await command.callback(_cog(), interaction, text)  # type: ignore[arg-type]

    answer = last_await(interaction.response.send_message)
    assert answer.args[0] == translate(GERMAN, f"global_chat.setup.closure.{problem}", limit=CLOSURE_MAX_DAYS)
    assert answer.kwargs["ephemeral"] is True
    toggle.assert_not_awaited()
    announced.lock.assert_not_awaited()
    announced.unlock.assert_not_awaited()


# noinspection PyUnresolvedReferences
@pytest.mark.usefixtures("runtime")
async def test_nothing_is_posted_for_a_server_that_is_gone(
    monkeypatch: pytest.MonkeyPatch, announced: SimpleNamespace
) -> None:
    monkeypatch.setattr(setup_service, "set_open", AsyncMock(return_value=(ToggleOutcome.CHANGED, None)))
    interaction = _interaction()

    await GlobalChatCommands.open_chat.callback(_cog(), interaction)  # type: ignore[arg-type]

    interaction.response.send_message.assert_awaited_once()
    announced.lock.assert_not_awaited()
    announced.unlock.assert_not_awaited()


async def test_the_commands_cog_is_registered() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await cog_module.setup(client)

    assert isinstance(last_await(client.add_cog).args[0], GlobalChatCommands)


#
#                                       LIFECYCLE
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


async def test_the_runtime_starts_when_the_bot_is_ready_and_stops_when_the_cog_goes(cog: Any) -> None:
    cog.runtime.start = AsyncMock()
    cog.runtime.stop = AsyncMock()

    await cog.on_ready()
    await cog.cog_unload()

    cog.runtime.start.assert_awaited_once()
    cog.runtime.stop.assert_awaited_once()


async def test_a_deleted_chat_channel_breaks_its_server_and_any_other_channel_does_not(cog: Any) -> None:
    connect(cog.runtime, 1, 10)

    await cog.on_guild_channel_delete(MagicMock(id=99))
    cog.mark_broken.assert_not_awaited()

    await cog.on_guild_channel_delete(MagicMock(id=10))
    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "channel_deleted")


async def test_removing_the_bot_breaks_a_connected_server_only(cog: Any) -> None:
    connect(cog.runtime, 1, 10)

    await cog.on_guild_remove(MagicMock(id=2))
    cog.mark_broken.assert_not_awaited()

    await cog.on_guild_remove(MagicMock(id=1))
    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "bot_removed")


async def test_a_deleted_webhook_breaks_the_server_but_a_changed_one_does_not(cog: Any) -> None:
    from discord import TextChannel

    connect(cog.runtime, 1, 10)  # its webhook has the ID 101
    channel = MagicMock(spec=TextChannel)
    channel.id = 10
    channel.webhooks = AsyncMock(return_value=[SimpleNamespace(id=555)])

    await cog.on_webhooks_update(channel)
    cog.mark_broken.assert_awaited_once_with(cog.runtime, 1, "webhook_deleted")

    cog.mark_broken.reset_mock()
    channel.webhooks = AsyncMock(return_value=[SimpleNamespace(id=555), SimpleNamespace(id=101)])
    await cog.on_webhooks_update(channel)
    cog.mark_broken.assert_not_awaited()


@pytest.mark.parametrize(
    "meanwhile",
    [
        pytest.param((20, 555), id="moved-to-another-channel"),
        pytest.param((10, 555), id="set-up-again-with-a-new-webhook"),
        pytest.param(None, id="removed"),
    ],
)
async def test_a_chat_that_was_set_up_again_while_discord_answered_is_not_broken_for_its_old_webhook(
    cog: Any, meanwhile: tuple[int, int] | None
) -> None:
    """`/global-chat setup` deletes the old webhook of a chat that moves: the event about it is answered with a list that
    lacks it - that is no reason to break the chat, which runs with another webhook now."""
    from discord import TextChannel

    connect(cog.runtime, 1, 10)  # its webhook has the ID 101
    channel = MagicMock(spec=TextChannel)
    channel.id = 10

    async def webhooks() -> list[Any]:
        cog.runtime.registry.remove(1)
        if meanwhile is not None:
            channel_id, webhook_id = meanwhile
            record = GuildRecord(1, channel_id, webhook_id, "token", "abc", GuildStatus.ACTIVE, None, NOW, None)
            cog.runtime.registry.put(record, ENGLISH)
        return [SimpleNamespace(id=999)]  # (not the old webhook, and not the new one either: it was made later)

    channel.webhooks = webhooks

    await cog.on_webhooks_update(channel)

    cog.mark_broken.assert_not_awaited()


async def test_webhook_changes_elsewhere_or_unreadable_ones_are_ignored(cog: Any) -> None:
    from discord import TextChannel

    connect(cog.runtime, 1, 10)
    other = MagicMock(spec=TextChannel)
    other.id = 99
    other.webhooks = AsyncMock()
    await cog.on_webhooks_update(other)
    other.webhooks.assert_not_awaited()

    thread = MagicMock()
    thread.id = 10  # not a chat channel (cannot happen for a registered one, but nothing may break)
    await cog.on_webhooks_update(thread)

    unreadable = MagicMock(spec=TextChannel)
    unreadable.id = 10
    unreadable.webhooks = AsyncMock(side_effect=Forbidden(SimpleNamespace(status=403, reason="x"), "no"))
    await cog.on_webhooks_update(unreadable)

    cog.mark_broken.assert_not_awaited()


async def test_a_new_language_of_a_server_reaches_the_registry(cog: Any) -> None:
    connect(cog.runtime, 1, 10, language=ENGLISH)

    await cog.on_guild_language_changed(1, GERMAN)

    assert cog.runtime.registry.get(1).language is GERMAN


async def test_members_and_changes_of_a_server_reach_the_statistics(cog: Any) -> None:
    member, guild = MagicMock(), MagicMock(id=1)

    await cog.on_member_join(member)
    await cog.on_member_remove(member)
    cog.runtime.stats.tracks.return_value = False
    await cog.on_guild_update(guild, guild)
    cog.runtime.stats.refresh.assert_not_called()

    cog.runtime.stats.tracks.return_value = True
    await cog.on_guild_update(guild, guild)

    cog.runtime.stats.member_joined.assert_called_once_with(member)
    cog.runtime.stats.member_left.assert_called_once_with(member)
    cog.runtime.stats.refresh.assert_called_once_with(guild)


# noinspection PyUnresolvedReferences
async def test_the_lifecycle_cog_is_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifecycle_module, "init_runtime", lambda _: make_runtime())
    client = MagicMock()
    client.add_cog = AsyncMock()

    await lifecycle_module.setup(client)

    assert isinstance(last_await(client.add_cog).args[0], GlobalChatLifecycle)
    assert GuildStatus.ACTIVE  # the states are part of the public enum
