from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from features.global_chat.common import team as team_module
from features.global_chat.rules import rules as rules_module
from tests.global_chat.rules.rules_support import HOME


# noinspection PyUnresolvedReferences
@pytest.fixture
def home_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """The home server of the tests is the one of the Global-Team."""
    monkeypatch.setattr(team_module, "HOME_GUILD_ID", str(HOME))


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database calls of the rules book, replaced."""
    mocks = SimpleNamespace(
        list_rules=AsyncMock(return_value=[]),
        get_counter=AsyncMock(return_value=0),
        save_rules=AsyncMock(),
        delete_rules=AsyncMock(return_value=True),
        add_to_counter=AsyncMock(),
    )
    for name, mock in vars(mocks).items():
        monkeypatch.setattr(rules_module, name, mock)
    return mocks
