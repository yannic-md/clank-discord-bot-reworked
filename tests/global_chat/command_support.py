from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, TextChannel

from features.global_chat.entrypoints.commands.design_choice import custom_design, design
from features.global_chat.entrypoints.commands.levels import level_menu, ranks_menu
from features.global_chat.entrypoints.commands.member import member_menu, user_settings
from features.global_chat.entrypoints.commands.sent_messages import message_finder, my_messages, own_messages
from features.global_chat.entrypoints.commands.server_setup import admin_menu, after_setup, closing, profile_menu

COMMAND_MODULES: tuple[ModuleType, ...] = (
    member_menu,
    admin_menu,
    closing,
    design,
    custom_design,
    level_menu,
    message_finder,
    my_messages,
    own_messages,
    after_setup,
    user_settings,
    profile_menu,
    ranks_menu,
)
"""The modules behind the commands of the Global-Chat (the cog only hands the work to them)."""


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
    user.display_name, user.bot = "Alice", False
    user.display_avatar.url = "https://cdn/alice.png"
    user.display_avatar.replace.return_value = SimpleNamespace(url="https://cdn/alice.png")
    user.guild.id = guild_id
    interaction.user = user
    interaction.guild.id = guild_id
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
    interaction.edit_original_response = AsyncMock()
    interaction.channel_id = 10
    return interaction
