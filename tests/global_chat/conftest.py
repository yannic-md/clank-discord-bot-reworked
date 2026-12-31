from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from features.global_chat.common import preferences as preferences_module


@pytest.fixture
def settings_db(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database calls of the user settings, replaced."""
    mocks = SimpleNamespace(
        list_user_settings=AsyncMock(return_value=[]),
        set_user_nickname=AsyncMock(return_value=True),
        reset_user_nickname=AsyncMock(),
        set_user_toggle=AsyncMock(),
        set_user_card_colour=AsyncMock(),
        set_user_message_colour=AsyncMock(),
        set_user_rank_name=AsyncMock(),
    )
    for name, mock in vars(mocks).items():
        monkeypatch.setattr(preferences_module, name, mock)
    return mocks
