from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.store import Persisted


def filled_save_modal(modal_class: type, session: Any, *, name: str = "Rules", icon: str = "") -> Any:
    """The modal that saves a template, with what somebody typed into it."""
    modal: Any = modal_class(session)
    modal.name_input, modal.icon_input = SimpleNamespace(value=name), SimpleNamespace(value=icon)
    return modal


def fake_template_store(monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> SimpleNamespace:
    """The saving and loading of templates in `module`, without a database: `existing` is what is stored, `save` records
    what is saved."""
    store = SimpleNamespace(existing=[], save=AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "save_user_template", store.save)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "load_user_templates", AsyncMock(side_effect=lambda user_id: list(store.existing)))
    return store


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
    assert session.edit_mode is False and session.target_message is None
    assert draft.db_id is None and session.library.loaded_db_ids == set()
