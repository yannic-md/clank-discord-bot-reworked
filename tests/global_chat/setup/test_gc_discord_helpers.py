import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import HTTPException, NotFound, Permissions, StageChannel, TextChannel, Thread, VoiceChannel

from features.global_chat.common.channels import is_chat_channel
from features.global_chat.common.permissions import SETUP_PERMISSIONS, bot_invite_url, missing_permissions, own_invite_url
from features.global_chat.setup.chat_webhook import (
    AVATAR_SIZE,
    WEBHOOK_NAME,
    find_or_create_chat_webhook,
)
from features.global_chat.setup.invites import ensure_invite

BOT = SimpleNamespace(id=1)


def _bot(avatar: bytes | Exception = b"picture") -> SimpleNamespace:
    """A bot whose profile picture (as `size`d PNG) is `avatar` - or cannot be loaded, if that is an error."""
    asset = MagicMock()
    asset.replace.return_value.read = (
        AsyncMock(side_effect=avatar) if isinstance(avatar, Exception) else AsyncMock(return_value=avatar)
    )
    return SimpleNamespace(id=1, display_avatar=asset)


@pytest.mark.parametrize("kind", [TextChannel, VoiceChannel, StageChannel])
def test_every_channel_with_a_text_chat_is_a_chat_channel(kind: type) -> None:
    assert is_chat_channel(MagicMock(spec=kind)) is True


@pytest.mark.parametrize("channel", [MagicMock(spec=Thread), None, "channel", 5])
def test_threads_and_everything_else_are_no_chat_channels(channel: object) -> None:
    assert is_chat_channel(channel) is False


def test_the_permissions_the_bot_lacks_are_listed_in_the_order_of_the_checklist() -> None:
    granted = Permissions(view_channel=True, send_messages=True, manage_webhooks=True, attach_files=True)
    channel = MagicMock()
    channel.permissions_for.return_value = granted
    member = MagicMock()

    assert missing_permissions(channel, member) == [
        "read_message_history",
        "manage_messages",
        "external_emojis",
        "embed_links",
        "manage_channels",
        "create_instant_invite",
    ]
    channel.permissions_for.assert_called_once_with(member)


def test_nothing_is_missing_when_everything_is_granted() -> None:
    channel = MagicMock()
    channel.permissions_for.return_value = Permissions.all()

    assert missing_permissions(channel, MagicMock()) == []
    assert "manage_webhooks" in SETUP_PERMISSIONS


def _webhook(*, user_id: int | None = 1, name: str = WEBHOOK_NAME, token: str | None = "token") -> SimpleNamespace:
    return SimpleNamespace(user=SimpleNamespace(id=user_id) if user_id is not None else None, name=name, token=token)


async def test_the_webhook_of_the_bot_with_the_right_name_is_reused() -> None:
    mine = _webhook()
    channel = MagicMock()
    channel.webhooks = AsyncMock(
        return_value=[
            _webhook(user_id=2),  # somebody else's
            _webhook(user_id=None),  # no owner known
            _webhook(name="Embed Builder"),  # the bot's, but of the builder: never taken over
            _webhook(token=None),  # unusable
            mine,
        ]
    )
    channel.create_webhook = AsyncMock()

    found: object = await find_or_create_chat_webhook(channel, BOT)  # type: ignore[arg-type]

    assert found is mine

    channel.create_webhook.assert_not_awaited()


async def test_a_webhook_is_created_with_the_name_and_the_profile_picture_of_the_bot_when_there_is_none() -> None:
    channel = MagicMock()
    channel.webhooks = AsyncMock(return_value=[_webhook(name="Embed Builder")])
    channel.create_webhook = AsyncMock(return_value="made")
    bot = _bot(b"picture")

    assert await find_or_create_chat_webhook(channel, bot) == "made"  # type: ignore[arg-type]

    assert WEBHOOK_NAME == "Clank's Global-Chat"
    assert channel.create_webhook.await_args.kwargs == {
        "name": "Clank's Global-Chat",
        "avatar": b"picture",
        "reason": "Global-Chat setup",
    }
    bot.display_avatar.replace.assert_called_once_with(size=AVATAR_SIZE, static_format="png")


async def test_a_webhook_is_created_without_a_picture_when_the_one_of_the_bot_cannot_be_loaded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    channel = MagicMock()
    channel.webhooks = AsyncMock(return_value=[])
    channel.create_webhook = AsyncMock(return_value="made")

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await find_or_create_chat_webhook(channel, _bot(_http_error(NotFound))) == "made"  # type: ignore[arg-type]

    assert channel.create_webhook.await_args.kwargs["avatar"] is None
    assert "Could not load the profile picture" in caplog.text


def _http_error(kind: type[HTTPException] = HTTPException) -> HTTPException:
    return kind(SimpleNamespace(status=404, reason="x"), {"code": 10006, "message": "Unknown Invite"})


async def test_an_invite_that_still_works_is_kept() -> None:
    client = MagicMock()
    client.fetch_invite = AsyncMock(return_value=SimpleNamespace(code="abc"))
    channel = MagicMock()

    assert await ensure_invite(client, channel, "abc") == "abc"

    client.fetch_invite.assert_awaited_once_with("abc", with_counts=False)
    channel.create_invite.assert_not_called()


async def test_an_invite_that_expired_is_replaced_by_a_permanent_one() -> None:
    client = MagicMock()
    client.fetch_invite = AsyncMock(side_effect=_http_error(NotFound))
    channel = MagicMock()
    channel.create_invite = AsyncMock(return_value=SimpleNamespace(code="new"))

    assert await ensure_invite(client, channel, "old") == "new"

    kwargs = channel.create_invite.await_args.kwargs
    assert (kwargs["max_age"], kwargs["max_uses"]) == (0, 0)


async def test_an_invite_is_not_replaced_while_discord_does_not_answer() -> None:
    client = MagicMock()
    client.fetch_invite = AsyncMock(side_effect=_http_error())
    channel = MagicMock()

    assert await ensure_invite(client, channel, "old") == "old"

    channel.create_invite.assert_not_called()


async def test_a_first_invite_is_made_and_a_failure_to_make_one_is_no_error() -> None:
    channel = MagicMock()
    channel.create_invite = AsyncMock(return_value=SimpleNamespace(code="first"))
    assert await ensure_invite(MagicMock(), channel, None) == "first"

    channel.create_invite = AsyncMock(side_effect=_http_error())
    assert await ensure_invite(MagicMock(), channel, None) is None


def test_the_link_to_add_the_bot_asks_for_what_the_chat_needs_and_exists_once_the_bot_knows_who_it_is() -> None:
    url = bot_invite_url(4242)

    assert "client_id=4242" in url
    assert "scope=bot+applications.commands" in url
    assert own_invite_url(SimpleNamespace(user=SimpleNamespace(id=4242))) == url  # type: ignore[arg-type]
    assert own_invite_url(SimpleNamespace(user=None)) is None  # type: ignore[arg-type]
