from typing import Any
from unittest.mock import AsyncMock

import pytest

from features.global_chat.message_flow import message_actions as actions_module
from features.global_chat.message_flow import store as store_module
from tests.global_chat.flow_support import World


# noinspection PyUnresolvedReferences
@pytest.fixture
async def world(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A running `World` without a database."""
    monkeypatch.setattr(store_module, "previous_message", AsyncMock(return_value=None))
    monkeypatch.setattr(store_module, "get_message", AsyncMock(return_value=None))
    monkeypatch.setattr(store_module, "get_deliveries", AsyncMock(return_value=[]))
    monkeypatch.setattr(actions_module, "record_edit", AsyncMock())
    monkeypatch.setattr(actions_module, "record_deletion", AsyncMock())
    running = World()
    yield running
    await running.queue.stop()
