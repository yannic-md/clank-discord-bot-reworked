from types import SimpleNamespace

import pytest

from features.misc.builder.embed.session import BuilderSession
from tests.interactive.screen_support import embed_session


def session_with_channel(*, manage_webhooks: bool = True, mention_everyone: bool = True) -> BuilderSession:
    """A new session whose channel tells what the author may do there."""
    session = embed_session()
    session.slashcmd_channel = SimpleNamespace(  # type: ignore[assignment]
        id=7,
        name="general",
        mention="<#7>",
        guild=SimpleNamespace(me=SimpleNamespace(display_name="Clank")),
        permissions_for=lambda member: SimpleNamespace(manage_webhooks=manage_webhooks, mention_everyone=mention_everyone),
    )
    return session


@pytest.fixture
def session() -> BuilderSession:
    return session_with_channel()
