from types import SimpleNamespace

import pytest

from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.editor import action_screens
from tests.interactive.screen_support import container_session, embed_session


@pytest.fixture(params=["embed", "container"])
def screens(request: pytest.FixtureRequest) -> SimpleNamespace:
    """The session and the screens of one builder - a test that uses it runs once for each builder."""
    if request.param == "embed":
        return SimpleNamespace(name="embed", session=embed_session(), views=embed_views)
    return SimpleNamespace(name="container", session=container_session(), views=container_views)


@pytest.fixture
def allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every role may be handed out by the user."""
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(action_screens, "role_problem", lambda role, creator, bot: None)
