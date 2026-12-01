import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import InteractionType

from features.misc.builder.interactive import listeners
from features.misc.builder.interactive.listeners import FormSubmissions, InteractiveCleanup
from features.misc.builder.interactive.runtime.handlers import FORM_PREFIX, InteractiveButton, InteractiveSelect


@pytest.fixture
def scheduled(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """What the listeners start in the background - collected, so that a test runs it when it is ready."""
    started: list[Any] = []
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "run_in_background", started.append)
    return started


async def _run(scheduled: list[Any]) -> None:
    await asyncio.gather(*scheduled)


def _cleanup(monkeypatch: pytest.MonkeyPatch, name: str) -> AsyncMock:
    deleting = AsyncMock()
    monkeypatch.setattr(listeners, name, deleting)
    return deleting


# ------------------------------------------------------------------ the weekly cleanup


async def test_the_weekly_cleanup_starts_and_stops_with_the_cog() -> None:
    cog = InteractiveCleanup(MagicMock())
    cog.weekly_cleanup.start, cog.weekly_cleanup.cancel = MagicMock(), MagicMock()  # type: ignore[method-assign]

    await cog.cog_load()
    cog.weekly_cleanup.start.assert_called_once_with()
    cog.weekly_cleanup.cancel.assert_not_called()

    await cog.cog_unload()
    cog.weekly_cleanup.cancel.assert_called_once_with()


async def test_the_cleanup_waits_until_the_bot_knows_its_servers() -> None:
    client = MagicMock(wait_until_ready=AsyncMock())

    await InteractiveCleanup(client).before_weekly_cleanup()

    client.wait_until_ready.assert_awaited_once_with()


# ------------------------------------------------------------------ at once, while the bot is online


async def test_the_items_of_a_deleted_message_are_dropped(monkeypatch: pytest.MonkeyPatch, scheduled: list[Any]) -> None:
    deleting = _cleanup(monkeypatch, "delete_items_for_messages")

    await InteractiveCleanup(MagicMock()).on_raw_message_delete(SimpleNamespace(message_id=5))  # type: ignore[arg-type]
    await _run(scheduled)

    deleting.assert_awaited_once_with([5])


async def test_the_items_of_messages_deleted_in_bulk_are_dropped(
    monkeypatch: pytest.MonkeyPatch, scheduled: list[Any]
) -> None:
    deleting = _cleanup(monkeypatch, "delete_items_for_messages")

    await InteractiveCleanup(MagicMock()).on_raw_bulk_message_delete(SimpleNamespace(message_ids={5, 6}))  # type: ignore[arg-type]
    await _run(scheduled)

    deleting.assert_awaited_once_with({5, 6})


async def test_the_items_of_a_deleted_channel_are_dropped(monkeypatch: pytest.MonkeyPatch, scheduled: list[Any]) -> None:
    deleting = _cleanup(monkeypatch, "delete_items_for_channel")

    await InteractiveCleanup(MagicMock()).on_guild_channel_delete(SimpleNamespace(id=7))  # type: ignore[arg-type]
    await _run(scheduled)

    deleting.assert_awaited_once_with(7)


async def test_the_items_of_a_deleted_thread_are_dropped(monkeypatch: pytest.MonkeyPatch, scheduled: list[Any]) -> None:
    deleting = _cleanup(monkeypatch, "delete_items_for_channel")

    await InteractiveCleanup(MagicMock()).on_raw_thread_delete(SimpleNamespace(thread_id=8))  # type: ignore[arg-type]
    await _run(scheduled)

    deleting.assert_awaited_once_with(8)


async def test_the_items_of_a_server_the_bot_was_removed_from_are_dropped(
    monkeypatch: pytest.MonkeyPatch, scheduled: list[Any]
) -> None:
    deleting = _cleanup(monkeypatch, "delete_items_for_guild")

    await InteractiveCleanup(MagicMock()).on_guild_remove(SimpleNamespace(id=9))  # type: ignore[arg-type]
    await _run(scheduled)

    deleting.assert_awaited_once_with(9)


async def test_a_cleanup_that_fails_is_only_logged(
    monkeypatch: pytest.MonkeyPatch, scheduled: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "delete_items_for_guild", AsyncMock(side_effect=RuntimeError("database is away")))

    await InteractiveCleanup(MagicMock()).on_guild_remove(SimpleNamespace(id=9))  # type: ignore[arg-type]
    await _run(scheduled)  # does not raise

    assert "Could not clean up interactive builder items" in caplog.text


# ------------------------------------------------------------------ submitted forms


def _submission(
    custom_id: object, *, kind: InteractionType = InteractionType.modal_submit, data: object = "given"
) -> MagicMock:
    interaction = MagicMock()
    interaction.type = kind
    interaction.data = {"custom_id": custom_id} if data == "given" else data
    return interaction


@pytest.fixture
def forms(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    handled, central = AsyncMock(), AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "handle_form_submit", handled)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(listeners, "error_handler", central)
    return SimpleNamespace(handled=handled, central=central)


async def test_a_submitted_form_is_carried_out(forms: SimpleNamespace) -> None:
    interaction = _submission(f"{FORM_PREFIX}:5")

    await FormSubmissions(MagicMock()).on_interaction(interaction)

    forms.handled.assert_awaited_once_with(interaction)
    forms.central.assert_not_awaited()


@pytest.mark.parametrize(
    "interaction",
    [
        _submission(f"{FORM_PREFIX}:5", kind=InteractionType.component),  # not a modal
        _submission("something-else:5"),  # a modal of something else
        _submission(12345),  # no text as the id
        _submission("", data=None),  # nothing to go by at all
    ],
)
async def test_everything_else_is_left_alone(forms: SimpleNamespace, interaction: MagicMock) -> None:
    await FormSubmissions(MagicMock()).on_interaction(interaction)

    forms.handled.assert_not_awaited()


async def test_a_form_that_fails_is_handed_to_the_central_handler(forms: SimpleNamespace) -> None:
    forms.handled.side_effect = RuntimeError("boom")
    interaction = _submission(f"{FORM_PREFIX}:5")

    await FormSubmissions(MagicMock()).on_interaction(interaction)

    forms.central.assert_awaited_once()
    assert forms.central.await_args_list[-1].args[0] is interaction and isinstance(
        forms.central.await_args_list[-1].args[1], RuntimeError
    )


# ------------------------------------------------------------------ loading and unloading


async def test_the_handlers_and_the_cogs_are_registered_and_unregistered() -> None:
    client = MagicMock(add_cog=AsyncMock())

    await listeners.setup(client)

    client.add_dynamic_items.assert_called_once_with(InteractiveButton, InteractiveSelect)
    assert [type(call.args[0]) for call in client.add_cog.await_args_list] == [InteractiveCleanup, FormSubmissions]

    await listeners.teardown(client)

    client.remove_dynamic_items.assert_called_once_with(InteractiveButton, InteractiveSelect)
