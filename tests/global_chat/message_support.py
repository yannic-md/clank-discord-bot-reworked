from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from discord import MessageType


def make_message(
    *,
    channel_id: int = 10,
    guild: bool = True,
    author_id: int = 5,
    bot: bool = False,
    webhook_id: int | None = None,
    message_type: MessageType = MessageType.default,
    content: str = "hello world",
    attachments: list[Any] | None = None,
    stickers: list[Any] | None = None,
    poll: object | None = None,
    embeds: list[Any] | None = None,
    mentions: list[Any] | None = None,
    message_id: int = 777,
) -> Any:
    """A message a user wrote in a channel, as far as the Global-Chat looks at it."""
    avatar = SimpleNamespace(url="https://cdn/alice.png")
    author = SimpleNamespace(
        id=author_id,
        bot=bot,
        name="alice",
        global_name="Alice",
        mention=f"<@{author_id}>",
        display_avatar=SimpleNamespace(replace=lambda **_: avatar),
    )
    channel = MagicMock()
    channel.id = channel_id
    channel.send = AsyncMock()
    message = SimpleNamespace(
        id=message_id,
        guild=MagicMock(id=1) if guild else None,
        author=author,
        webhook_id=webhook_id,
        type=message_type,
        channel=channel,
        content=content,
        clean_content=content,
        attachments=attachments if attachments is not None else [],
        stickers=stickers if stickers is not None else [],
        poll=poll,
        embeds=embeds if embeds is not None else [],
        mentions=mentions if mentions is not None else [],
        reference=None,
        delete=AsyncMock(),
    )
    return message
