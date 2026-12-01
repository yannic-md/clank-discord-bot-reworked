from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException, NotFound, Webhook

from core.enums.language import SupportedLanguage
from features.misc.builder import webhook as shared
from features.misc.builder.webhook import (
    WEBHOOK_LIMIT_ERROR_CODE,
    resolve_new_sender,
    webhook_forbidden_text,
    webhook_invalid_text,
    webhook_limit_text,
)

EN = SupportedLanguage.ENGLISH


def _http(status: int, code: int = 0) -> HTTPException:
    return HTTPException(SimpleNamespace(status=status, reason="x"), {"code": code, "message": "problem"})


def _session(language: SupportedLanguage = EN) -> Any:
    channel = MagicMock(id=7, **{"__str__.return_value": "#general"})
    return SimpleNamespace(language=language, target_channel=channel, slashcmd_channel=SimpleNamespace(id=9))


def _client() -> MagicMock:
    return MagicMock(user=SimpleNamespace(id=1, name="Clank"))


@pytest.fixture
def channel_webhook(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """`find_webhook` finds a webhook of the target channel."""
    found = SimpleNamespace(url="https://hook/found", name="Found")
    mock = AsyncMock(return_value=found)
    monkeypatch.setattr(shared, "find_webhook", mock)
    return mock


async def test_the_webhook_of_the_target_channel_is_used_without_a_pasted_url(channel_webhook: AsyncMock) -> None:
    session = _session()

    sender, error = await resolve_new_sender(
        _client(), session, username="Clank", avatar_url="https://img/a.png", webhook_url=""
    )

    assert error is None and sender is not None
    assert (sender.username, sender.avatar_url, sender.webhook_url) == ("Clank", "https://img/a.png", "https://hook/found")
    assert sender.validated_channel_id == 7 and not sender.explicit_url and sender.display_name == "Found"
    assert channel_webhook.await_args_list[-1].args[:2] == (session.target_channel, "Clank")


async def test_a_pasted_webhook_is_checked_and_used_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    pasted = SimpleNamespace(url="https://hook/pasted", channel_id=42, name="Pasted")
    from_url = MagicMock(return_value=SimpleNamespace(fetch=AsyncMock(return_value=pasted)))
    monkeypatch.setattr(Webhook, "from_url", from_url)
    find = AsyncMock()
    monkeypatch.setattr(shared, "find_webhook", find)

    sender, error = await resolve_new_sender(
        _client(), _session(), username=None, avatar_url=None, webhook_url="https://discord.com/api/webhooks/1/x"
    )

    assert error is None and sender is not None
    assert sender.explicit_url and sender.webhook_url == "https://hook/pasted" and sender.validated_channel_id == 42
    assert sender.username is None and sender.avatar_url is None
    find.assert_not_awaited()


@pytest.mark.parametrize(
    "failure", [ValueError("not a url"), NotFound(SimpleNamespace(status=404, reason="x"), "gone"), _http(401)]
)
async def test_a_pasted_webhook_that_cannot_be_fetched_is_reported(
    monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    def from_url(_url: str, **_: object) -> SimpleNamespace:
        if isinstance(failure, ValueError):
            raise failure
        return SimpleNamespace(fetch=AsyncMock(side_effect=failure))

    monkeypatch.setattr(Webhook, "from_url", from_url)

    sender, error = await resolve_new_sender(_client(), _session(), username="x", avatar_url=None, webhook_url="nonsense")

    assert sender is None and error == webhook_invalid_text(EN)


async def test_missing_permission_for_webhooks_is_reported(channel_webhook: AsyncMock) -> None:
    channel_webhook.side_effect = Forbidden(SimpleNamespace(status=403, reason="x"), "no")
    session = _session()

    sender, error = await resolve_new_sender(_client(), session, username=None, avatar_url=None, webhook_url="")

    assert sender is None and error == webhook_forbidden_text(session, session.target_channel)


async def test_a_channel_with_too_many_webhooks_is_reported(channel_webhook: AsyncMock) -> None:
    channel_webhook.side_effect = _http(400, WEBHOOK_LIMIT_ERROR_CODE)
    session = _session()

    sender, error = await resolve_new_sender(_client(), session, username=None, avatar_url=None, webhook_url="")

    assert sender is None and error == webhook_limit_text(session, session.target_channel)


async def test_any_other_refusal_of_discord_is_not_hidden(channel_webhook: AsyncMock) -> None:
    channel_webhook.side_effect = _http(500, 0)

    with pytest.raises(HTTPException):
        await resolve_new_sender(_client(), _session(), username=None, avatar_url=None, webhook_url="")


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_error_texts_are_translated(language: SupportedLanguage) -> None:
    session = _session(language)

    for text in (
        webhook_forbidden_text(session, session.target_channel),
        webhook_limit_text(session, session.target_channel),
        webhook_invalid_text(language),
    ):
        assert text and "builder.errors" not in text and "{" not in text
