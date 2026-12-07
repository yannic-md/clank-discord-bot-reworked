from collections.abc import Mapping, Sequence
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import NotFound
from discord.ui import Button

from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.persistence.store import Persisted
from tests.interactive.screen_support import make_interaction


def filled_save_modal(
    modal_class: type, session: Any, *, name: str = "Rules", icon: str = "", scope: str | None = None
) -> Any:
    """The modal that saves a template, with what somebody typed into it."""
    modal: Any = modal_class(session)
    fields = modal.fields
    fields.name_input, fields.icon_input = SimpleNamespace(value=name), SimpleNamespace(value=icon)
    modal.name_input, modal.icon_input = fields.name_input, fields.icon_input
    if scope is not None:
        fields.scope_select = SimpleNamespace(values=[scope])
    return modal


def fake_persistence(monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> SimpleNamespace:
    """The persistence of the buttons of a message in `module`, replaced by mocks: what was `persisted`, and the calls to
    `persist`, `rollback` and `attach`."""
    persisted = Persisted()
    persist, rollback, attach = AsyncMock(return_value=persisted), AsyncMock(), AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "persist_items", persist)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "rollback", rollback)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "attach", attach)
    return SimpleNamespace(persisted=persisted, persist=persist, rollback=rollback, attach=attach)


def a_stored_button(session: Any) -> ItemDraft:
    """A button of the session that is stored already (it sat on the message that is being edited)."""
    library: InteractiveLibrary = session.library
    draft = library.new_draft(DraftKind.BUTTON, label="Gamer", db_id=9)
    library.loaded_db_ids.add(9)
    return draft


def assert_back_to_sending(session: Any, draft: ItemDraft) -> None:
    """The message that was being edited is gone: the session sends a new one again, and its buttons are new as well."""
    assert session.edit_mode is False
    assert session.target_message is None
    assert draft.db_id is None
    assert session.library.loaded_db_ids == set()


async def expiring_without_a_message(view: Any) -> None:
    """A screen that was never sent can expire - there is nothing to disable."""
    view.message = None
    await view.on_timeout()  # does not raise


async def expiring_with_a_message(view: Any, controls: Sequence[Any]) -> None:
    """A screen that was sent disables its controls - in the message - when it expires."""
    message = MagicMock(edit=AsyncMock())
    view.message = message

    await view.on_timeout()

    assert all(control.disabled for control in controls)
    message.edit.assert_awaited_once_with(view=view)


async def expiring_after_the_message_is_gone(view: Any) -> None:
    """A screen whose message is gone meanwhile still expires without an error."""
    message = MagicMock(edit=AsyncMock(side_effect=NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone")))
    view.message = message

    await view.on_timeout()

    message.edit.assert_awaited_once()


async def erroring_into_the_handler(view: Any, monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> None:
    """An error a control of the screen raises goes to the central error handler of `module`."""
    handler = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "error_handler", handler)
    interaction, error = make_interaction(), ValueError("boom")

    await view.on_error(interaction, error, Button())

    handler.assert_awaited_once_with(interaction, error)


def reread[T](value: T) -> T:
    """A value read again. A type checker that saw an attribute assigned believes it still is what it was set to, however
    much the code under test changed it meanwhile - and takes what is asserted of it afterwards for unreachable. Read through
    a call, only its type is believed."""
    return value


def stub() -> Any:
    """An awaitable mock that stands in for whatever is called and awaited (what a modal hands its answer to, a callback).
    It is typed `Any`: to a type checker it is none of the protocols it stands in for."""
    return AsyncMock()


def put(target: object, /, **inputs: object) -> None:
    """Give a modal, a form or a session what somebody typed or chose: the input (the dropdown, the upload) is replaced by a
    stand-in that holds just that. It is done here, as a stand-in is no input to a type checker - and has to be put where one
    is nevertheless."""
    for name, stand_in in inputs.items():
        setattr(target, name, stand_in)


def dicts(*items: Mapping[Any, Any]) -> list[dict[str, object]]:
    """Embeds, buttons or components the way a test writes them down - as the list the code takes. (A type checker that reads
    a list of dict literals on its own types them by their literal keys, and no `list[dict[str, object]]` takes those.)"""
    return [dict(item) for item in items]
