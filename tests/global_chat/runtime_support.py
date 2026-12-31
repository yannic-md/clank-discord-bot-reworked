from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.enums.global_chat import GuildStatus, MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.registry import GuildConfig
from features.global_chat.runtime import GlobalChatRuntime

NOW = datetime(2026, 12, 7, 12, 0, 0)


def make_runtime() -> Any:
    """A runtime on a fake bot: nothing is loaded or started, the parts that talk to Discord are mocks (so it is typed
    `Any`: tests read `runtime.queue.revive.assert_called...`)."""
    client = MagicMock()
    client.user = SimpleNamespace(id=1, name="Clank")
    runtime = GlobalChatRuntime(client)
    runtime.queue = MagicMock()
    # (no picture of a rank is fetched: a card is drawn without one unless a test says so)
    runtime.rank_icons = MagicMock(of=AsyncMock(return_value=None))
    # (no server is counted unless a test says so)
    runtime.stats = MagicMock(get=MagicMock(return_value=None), load_description=AsyncMock())
    return runtime


def connect(
    runtime: Any,
    guild_id: int = 1,
    channel_id: int = 10,
    *,
    status: GuildStatus = GuildStatus.ACTIVE,
    language: SupportedLanguage = SupportedLanguage.ENGLISH,
    invite: str | None = "abc",
    parent: int | None = None,
    design: MessageDesign = MessageDesign.CONTAINER,
    invite_public: bool | None = True,
) -> GuildConfig:
    """Put a connected server into the registry of `runtime` (`parent` makes its chat a thread of that channel). Its admins
    let the others have the invite (`None`: they never chose)."""
    record = GuildRecord(
        guild_id,
        channel_id,
        100 + guild_id,
        "secret-token",
        invite,
        status,
        None,
        NOW,
        parent,
        design=design,
        invite_public=invite_public,
    )
    return runtime.registry.put(record, language)


def stored(**fields: Any) -> AsyncMock:
    """An `AsyncMock` for a repository function."""
    return AsyncMock(**fields)
