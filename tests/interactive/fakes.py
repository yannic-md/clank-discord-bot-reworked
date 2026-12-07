from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from discord import Member


@dataclass(frozen=True)
class FakeRole:
    """The parts of `discord.Role` the interactive builder looks at; roles order by `position`."""

    id: int
    position: int = 1
    managed: bool = False
    default: bool = False

    def is_default(self) -> bool:
        return self.default

    def __lt__(self, other: FakeRole) -> bool:
        return self.position < other.position

    def __ge__(self, other: FakeRole) -> bool:
        return self.position >= other.position


class FakePermissions:
    """Like `discord.Permissions`: every permission that was not granted reads as `False`."""

    def __init__(self, granted: tuple[str, ...]) -> None:
        self._granted = granted

    def __getattr__(self, name: str) -> bool:
        return name in self._granted


@dataclass
class FakeMember:
    """The parts of `discord.Member` the interactive builder looks at."""

    id: int = 1
    roles: list[FakeRole] = field(default_factory=list)
    permissions: tuple[str, ...] = ()
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC) - timedelta(days=1000))
    joined_at: datetime | None = field(default_factory=lambda: datetime.now(UTC) - timedelta(days=1000))
    guild: Any = None

    @property
    def guild_permissions(self) -> FakePermissions:
        return FakePermissions(self.permissions)

    @property
    def top_role(self) -> FakeRole:
        return max(self.roles, key=lambda role: role.position)


def sample_author() -> Any:
    """The person who sets the builder up - whom a message is previewed for."""
    return SimpleNamespace(
        id=5,
        mention="<@5>",
        name="yannic",
        display_name="Yannic",
        created_at=datetime(2019, 5, 5, tzinfo=UTC),
        joined_at=datetime(2020, 6, 6, tzinfo=UTC),
        guild_permissions=SimpleNamespace(manage_guild=False),
    )


def sample_channel() -> Any:
    """A channel of a guild called Clank HQ, which has 42 members."""
    guild = SimpleNamespace(name="Clank HQ", member_count=42, members=[])
    return SimpleNamespace(id=7, mention="<#7>", guild=guild)


def click_interaction(guild_id: int, roles: Sequence[object] | None = None) -> MagicMock:
    """The interaction of a member (id 5, with these roles, whose account and membership are old enough for any restriction)
    who uses a button, dropdown or form of the server `guild_id`."""
    guild: Any = SimpleNamespace(id=guild_id)
    member = MagicMock(spec=Member)
    member.id = 5
    member.roles = list(roles or [])
    member.guild = guild
    member.created_at = datetime.now(UTC) - timedelta(days=900)
    member.joined_at = datetime.now(UTC) - timedelta(days=900)
    interaction = MagicMock()
    interaction.user = member
    interaction.guild = guild
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction
