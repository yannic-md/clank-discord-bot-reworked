from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from discord import Embed, Forbidden, HTTPException, NotFound
from discord.ui import LayoutView
from discord.utils import MISSING

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.enums.global_chat import GuildStatus, QueuePriority
from core.enums.language import SupportedLanguage
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.delivery import sender as sender_module
from features.global_chat.delivery.jobs import (
    DeliveryAction,
    DeliveryJob,
    MessageGoneError,
    PermanentError,
    RateLimitedError,
    TargetGoneError,
    TransientError,
)
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.delivery.sender import WebhookSender, to_delivery_error
from tests.global_chat.queue_support import last_await

NOW = datetime(2026, 12, 7, 12, 0, 0)


def _response(status: int, headers: dict[str, str] | None = None) -> Any:
    return SimpleNamespace(status=status, reason="reason", headers=headers or {})


def _error(kind: type[HTTPException], status: int, code: int = 0, headers: dict[str, str] | None = None) -> HTTPException:
    return kind(_response(status, headers), {"code": code, "message": "text"})


#
#                                       WHAT DISCORD ANSWERED
#


@pytest.mark.parametrize(
    ("error", "expected", "reason"),
    [
        (_error(NotFound, 404, 10015), TargetGoneError, "not_found_10015"),
        (_error(NotFound, 404, 10003), TargetGoneError, "not_found_10003"),
        (_error(NotFound, 404, 10008), MessageGoneError, "message_missing"),
        (_error(Forbidden, 403, 50013), TargetGoneError, "forbidden"),
        (_error(HTTPException, 401, 50027), TargetGoneError, "invalid_token"),
        (_error(HTTPException, 502), TransientError, "http_502"),
        (_error(HTTPException, 400, 50035), PermanentError, "http_400_50035"),
        (aiohttp.ClientConnectionError("down"), TransientError, "ClientConnectionError"),
        (TimeoutError(), TransientError, "TimeoutError"),
    ],
)
def test_the_answers_of_discord_are_translated_for_the_queue(error: BaseException, expected: type, reason: str) -> None:
    translated = to_delivery_error(error)

    assert type(translated) is expected
    assert str(translated) == reason


def test_a_missing_webhook_is_certain_but_a_403_is_not() -> None:
    gone = to_delivery_error(_error(NotFound, 404, 10015))
    forbidden = to_delivery_error(_error(Forbidden, 403))
    token = to_delivery_error(_error(HTTPException, 401))

    assert isinstance(gone, TargetGoneError)
    assert isinstance(forbidden, TargetGoneError)
    assert isinstance(token, TargetGoneError)
    assert (gone.definitive, forbidden.definitive, token.definitive) == (True, False, True)


@pytest.mark.parametrize(("header", "seconds"), [("2.5", 2.5), (None, 5.0), ("soon", 5.0)])
def test_a_429_pauses_the_server_for_as_long_as_discord_says(header: str | None, seconds: float) -> None:
    headers = {"Retry-After": header} if header is not None else {}

    translated = to_delivery_error(_error(HTTPException, 429, headers=headers))

    assert isinstance(translated, RateLimitedError)
    assert translated.retry_after == seconds


#
#                                       THE JOBS
#


class FakeWebhook:
    """The webhook of a server: remembers what is done through it."""

    def __init__(self, webhook_id: int, token: str) -> None:
        self.id, self.token = webhook_id, token
        self.send = AsyncMock(return_value=SimpleNamespace(id=777))
        self.edit_message = AsyncMock()
        self.delete_message = AsyncMock()


class Harness:
    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.made: list[FakeWebhook] = []
        self.registry = GuildRegistry()
        self.copies = SimpleNamespace(webhook_message_id=AsyncMock(return_value=555))
        self.client = MagicMock()
        self.threads = SimpleNamespace(prepare=AsyncMock(), recover=AsyncMock(return_value=False))
        self.sender = WebhookSender(self.client, self.registry, self.copies, self.threads)  # type: ignore[arg-type]

        def partial(webhook_id: int, token: str, *, client: object) -> FakeWebhook:
            assert client is self.client
            self.made.append(FakeWebhook(webhook_id, token))
            return self.made[-1]

        monkeypatch.setattr(sender_module, "Webhook", SimpleNamespace(partial=partial))
        self.connect(1, token="token-1")

    def connect(self, guild_id: int, *, token: str, webhook_id: int = 100) -> None:
        record = GuildRecord(guild_id, 10 + guild_id, webhook_id, token, None, GuildStatus.ACTIVE, None, NOW)
        self.registry.put(record, SupportedLanguage.ENGLISH)

    @property
    def webhook(self) -> FakeWebhook:
        return self.made[-1]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(monkeypatch)


def _job(action: DeliveryAction = DeliveryAction.SEND, payload: OutgoingMessage | None = None, **fields: Any) -> DeliveryJob:
    return DeliveryJob(1, 42, action, QueuePriority.USER_MESSAGE, payload or OutgoingMessage(content="hi"), **fields)


async def test_a_message_is_sent_without_pinging_anybody_and_the_id_of_the_copy_is_returned(harness: Harness) -> None:
    message = OutgoingMessage(
        content="hello", username="Alice", avatar_url="https://cdn/a.png", files=(OutgoingFile("a.png", b"data", "alt"),)
    )

    copy_id = await harness.sender.deliver(_job(payload=message))

    assert copy_id == 777
    arguments = last_await(harness.webhook.send).kwargs
    assert (arguments["content"], arguments["username"], arguments["avatar_url"]) == ("hello", "Alice", "https://cdn/a.png")
    assert arguments["wait"] is True
    assert arguments["allowed_mentions"].everyone is False
    assert arguments["allowed_mentions"].users is False
    assert arguments["allowed_mentions"].roles is False
    assert arguments["view"] is MISSING
    (file,) = arguments["files"]
    assert (file.filename, file.description) == ("a.png", "alt")
    assert file.fp.read() == b"data"


async def test_a_spoiler_stays_a_spoiler_whether_its_name_or_its_flag_says_so(harness: Harness) -> None:
    message = OutgoingMessage(
        files=(
            OutgoingFile("SPOILER_media-1.png", b"1"),  # (the media step names a spoiler like this)
            OutgoingFile("media-2.png", b"2", spoiler=True),
            OutgoingFile("media-3.png", b"3"),
        )
    )

    await harness.sender.deliver(_job(payload=message))

    files = last_await(harness.webhook.send).kwargs["files"]
    assert [(file.filename, file.spoiler) for file in files] == [
        ("SPOILER_media-1.png", True),  # Discord covers a file by this prefix: it must still be there
        ("SPOILER_media-2.png", True),
        ("media-3.png", False),
    ]
    assert [file.fp.read() for file in files] == [b"1", b"2", b"3"]


async def test_a_layout_is_sent_as_it_is_and_what_is_not_given_is_left_to_the_webhook(harness: Harness) -> None:
    view = MagicMock()

    await harness.sender.deliver(_job(payload=OutgoingMessage(view=view)))

    arguments = last_await(harness.webhook.send).kwargs
    assert arguments["view"] is view
    assert (arguments["content"], arguments["username"], arguments["avatar_url"], arguments["files"]) == (MISSING,) * 4
    assert arguments["embeds"] is MISSING


async def test_embeds_are_sent_with_the_name_and_picture_of_the_webhook_and_edited_in_place(harness: Harness) -> None:
    embed = Embed(title="Alice")

    await harness.sender.deliver(_job(payload=OutgoingMessage(embeds=(embed,))))
    await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(embeds=(embed,)), copy_id=9))

    sent = last_await(harness.webhook.send).kwargs
    assert sent["embeds"] == [embed]
    assert (sent["username"], sent["avatar_url"], sent["view"], sent["content"]) == (MISSING,) * 4
    edit = last_await(harness.webhook.edit_message).kwargs
    assert (edit["embeds"], edit["view"], edit["content"]) == ([embed], MISSING, None)


async def test_the_webhook_of_a_server_is_made_once_and_made_again_when_the_server_gets_a_new_one(harness: Harness) -> None:
    await harness.sender.deliver(_job())
    await harness.sender.deliver(_job())
    assert len(harness.made) == 1

    harness.connect(1, token="token-2")
    await harness.sender.deliver(_job())

    assert [(webhook.id, webhook.token) for webhook in harness.made] == [(100, "token-1"), (100, "token-2")]


async def test_a_server_that_is_not_connected_is_gone(harness: Harness) -> None:
    with pytest.raises(TargetGoneError) as raised:
        await harness.sender.deliver(DeliveryJob(99, 42, DeliveryAction.SEND, QueuePriority.USER_MESSAGE))

    assert raised.value.reason == "not_connected"
    assert raised.value.definitive is True


async def test_what_discord_answers_while_sending_is_raised_translated(harness: Harness) -> None:
    await harness.sender.deliver(_job())
    harness.webhook.send.side_effect = _error(Forbidden, 403, 50013)

    with pytest.raises(TargetGoneError):
        await harness.sender.deliver(_job())


def _refused(field: str) -> HTTPException:
    """What Discord answers to a form with a wrong value in `field`."""
    errors = {field: {"_errors": [{"code": "INVALID", "message": "not allowed"}]}}
    return HTTPException(_response(400), {"code": 50035, "message": "Invalid Form Body", "errors": errors})


async def test_a_message_with_a_refused_name_is_sent_under_the_name_of_the_webhook(harness: Harness) -> None:
    await harness.sender.deliver(_job())
    harness.webhook.send.side_effect = [_refused("username"), SimpleNamespace(id=778)]
    message = OutgoingMessage(content="hi", username="Odd", files=(OutgoingFile("a.png", b"data"),))

    assert await harness.sender.deliver(_job(payload=message)) == 778

    arguments = last_await(harness.webhook.send).kwargs
    assert arguments["username"] is MISSING and arguments["content"] == "hi"
    assert [file.fp.read() for file in arguments["files"]] == [b"data"]  # a fresh upload


@pytest.mark.parametrize(
    ("field", "username"), [("content", "Odd"), ("username", None)], ids=["something else is wrong", "no name was given"]
)
async def test_any_other_refusal_is_not_tried_again(harness: Harness, field: str, username: str | None) -> None:
    await harness.sender.deliver(_job())
    harness.webhook.send.side_effect = [_refused(field), SimpleNamespace(id=778)]

    with pytest.raises(PermanentError):
        await harness.sender.deliver(_job(payload=OutgoingMessage(content="hi", username=username)))


async def test_an_edit_changes_the_copy_with_the_given_id_and_keeps_layouts_and_texts_apart(harness: Harness) -> None:
    view = MagicMock()

    assert await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(content="new"), copy_id=9)) is None
    await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(view=view), copy_id=9))

    text, layout = harness.webhook.edit_message.await_args_list
    assert text.args == (9,)
    assert (text.kwargs["content"], text.kwargs["view"]) == ("new", MISSING)
    assert (layout.kwargs["content"], layout.kwargs["view"]) == (MISSING, view)
    assert text.kwargs["allowed_mentions"].users is False
    harness.copies.webhook_message_id.assert_not_awaited()


async def test_a_copy_that_is_edited_into_a_layout_loses_its_text_and_embeds(harness: Harness) -> None:
    view = LayoutView()

    await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(view=view), copy_id=9))

    arguments = last_await(harness.webhook.edit_message).kwargs
    assert (arguments["content"], arguments["embeds"], arguments["view"]) == (None, [], view)


async def test_the_copy_of_an_edit_is_looked_up_when_the_job_does_not_know_it(harness: Harness) -> None:
    await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(content="new")))

    harness.copies.webhook_message_id.assert_awaited_once_with(42, 1)
    assert last_await(harness.webhook.edit_message).args == (555,)


async def test_an_edit_of_a_message_without_a_copy_fails_for_good(harness: Harness) -> None:
    harness.copies.webhook_message_id.return_value = None

    with pytest.raises(MessageGoneError):
        await harness.sender.deliver(_job(DeliveryAction.EDIT, OutgoingMessage(content="new")))


async def test_a_delete_removes_the_copy_and_has_nothing_to_do_without_one(harness: Harness) -> None:
    await harness.sender.deliver(_job(DeliveryAction.DELETE))
    harness.webhook.delete_message.assert_awaited_once_with(555, thread=MISSING)

    harness.webhook.delete_message.reset_mock()
    harness.copies.webhook_message_id.return_value = None
    await harness.sender.deliver(_job(DeliveryAction.DELETE))
    harness.webhook.delete_message.assert_not_awaited()


async def test_a_copy_that_is_deleted_already_is_a_success_but_any_other_404_is_not(harness: Harness) -> None:
    await harness.sender.deliver(_job(DeliveryAction.DELETE))
    harness.webhook.delete_message.side_effect = _error(NotFound, 404, 10008)
    await harness.sender.deliver(_job(DeliveryAction.DELETE))

    harness.webhook.delete_message.side_effect = _error(NotFound, 404, 10015)
    with pytest.raises(TargetGoneError):
        await harness.sender.deliver(_job(DeliveryAction.DELETE))
