from types import ModuleType
from typing import Any

import pytest

from features.global_chat.entrypoints.commands import after_setup, closing, cog, design, message_finder, own_messages

COMMAND_MODULES: tuple[ModuleType, ...] = (cog, closing, design, message_finder, own_messages, after_setup)
"""The modules that make up the slash commands of the Global-Chat (the cog and what it hands the work to)."""


def patch_commands(monkeypatch: pytest.MonkeyPatch, name: str, value: Any) -> None:
    """Replace a name (`get_runtime`, `get_language`, `utc_now` ...) in every command module that uses it."""
    patched: int = 0
    for module in COMMAND_MODULES:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            patched += 1
    assert patched, f"no command module has a name {name!r}"
