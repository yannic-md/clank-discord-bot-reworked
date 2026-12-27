from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, TextChannel

from features.global_chat.entrypoints.commands import (
    after_setup,
    closing,
    cog,
    design,
    message_finder,
    own_messages,
    user_settings,
)

COMMAND_MODULES: tuple[ModuleType, ...] = (cog, closing, design, message_finder, own_messages, after_setup, user_settings)
"""The modules that make up the slash commands of the Global-Chat (the cog and what it hands the work to)."""


def patch_commands(monkeypatch: pytest.MonkeyPatch, name: str, value: Any) -> None:
    """Replace a name (`get_runtime`, `get_language`, `utc_now` ...) in every command module that uses it."""
    patched: int = 0
    for module in COMMAND_MODULES:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            patched += 1
    assert patched, f"no command module has a name {name!r}"


def admin_interaction(guild_id: int = 1) -> MagicMock:
    """A command of an admin ("Alice", `alice_01`, id 5) in a text channel of the server `guild_id`: the user is a member,
    as the builders need one."""
    interaction = MagicMock()
    interaction.guild_id = guild_id
    user = MagicMock(spec=Member)
    user.id = 5
    user.name, user.global_name, user.status = "alice_01", "Alice", "online"
    user.display_avatar.replace.return_value = SimpleNamespace(url="https://cdn/alice.png")
    user.guild.id = guild_id
    interaction.user = user
    interaction.guild.get_member.return_value = user
    channel = MagicMock(spec=TextChannel)
    channel.permissions_for.return_value = MagicMock(manage_webhooks=True)
    interaction.channel = channel
    interaction.response.is_done = MagicMock(return_value=False)
    for name in ("defer", "send_message", "send_modal", "edit_message"):
        setattr(interaction.response, name, AsyncMock())
    interaction.followup.send = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.delete_original_response = AsyncMock()
    return interaction
