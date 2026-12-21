from typing import Any
from unittest.mock import MagicMock

from discord import Member

HOME = 4242
"""The ID of the home server in the tests: its administrators are the Global-Team."""


def team_member(*, guild_id: int = HOME, administrator: bool = True) -> Any:
    """A member of the server `guild_id`, with or without the administrator permission."""
    member = MagicMock(spec=Member)
    member.id = 5
    member.guild = MagicMock(id=guild_id)
    member.guild_permissions = MagicMock(administrator=administrator, manage_guild=administrator)
    return member
