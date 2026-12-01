from types import SimpleNamespace

import pytest

from features.misc.builder.container.session import ContainerBuilderSession
from tests.interactive.screen_support import container_session


def session_with_channel(*, manage_webhooks: bool = True) -> ContainerBuilderSession:
    """A new session (seeded with its one text) whose channel tells what the author may do there."""
    session = container_session()
    session.slashcmd_channel = SimpleNamespace(  # type: ignore[assignment]
        id=7,
        name="general",
        mention="<#7>",
        guild=SimpleNamespace(me=SimpleNamespace(display_name="Clank")),
        permissions_for=lambda member: SimpleNamespace(manage_webhooks=manage_webhooks, mention_everyone=True),
    )
    return session


@pytest.fixture
def session() -> ContainerBuilderSession:
    return session_with_channel()
