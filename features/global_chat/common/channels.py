from collections.abc import Callable
from typing import Any, TypeGuard, cast

from discord import Client, ForumChannel, PartialMessage, StageChannel, TextChannel, Thread, VoiceChannel
from discord.abc import Messageable

WebhookChannel = TextChannel | VoiceChannel | StageChannel | ForumChannel
"""The channels a webhook can be made in. The webhook of a Global-Chat that runs in a thread belongs to the channel of the
thread (a text channel or a forum)."""

ChatChannel = TextChannel | VoiceChannel | StageChannel | Thread
"""The channels a Global-Chat can run in: every one with a text chat that a webhook can post to (text, announcement,
voice and stage channels) and the threads of text channels and forums, including a post of a forum. A forum itself is no
chat: it is not one continuous conversation."""


def is_chat_channel(channel: Any) -> TypeGuard[ChatChannel]:
    """Whether the Global-Chat can run in `channel`: a thread counts if the channel it belongs to is a text channel or a
    forum (and known to the bot - a thread whose channel it does not know cannot get a webhook)."""
    if isinstance(channel, Thread):
        return isinstance(channel.parent, TextChannel | ForumChannel)
    return isinstance(channel, TextChannel | VoiceChannel | StageChannel)


def is_webhook_channel(channel: Any) -> TypeGuard[WebhookChannel]:
    """Whether a webhook can be made in `channel` (a thread has none of its own)."""
    return isinstance(channel, TextChannel | VoiceChannel | StageChannel | ForumChannel)


def webhook_channel_of(channel: ChatChannel) -> WebhookChannel:
    """The channel the webhook of a Global-Chat in `channel` belongs to: the channel itself, or the one a thread is in."""
    if isinstance(channel, Thread):
        parent = channel.parent
        assert isinstance(parent, TextChannel | ForumChannel)  # `is_chat_channel` only lets such threads in
        return parent
    return channel


def messageable_channel(client: Client, channel_id: int) -> Messageable | None:
    """The channel with this ID if the bot knows it and a message can be sent to it, else `None`.

    `Client.get_channel` gives every kind of channel (a category or a forum has no messages to send to) and a type checker
    does not take `hasattr` as proof of a method - so the type is stated here, once."""
    channel = client.get_channel(channel_id)
    return cast(Messageable, channel) if hasattr(channel, "send") else None


def partial_message(client: Client, channel_id: int, message_id: int) -> PartialMessage | None:
    """A handle on a message (no request is made) in a channel the bot knows; `None` if it does not know the channel or the
    channel has no messages of its own (a category, a forum)."""
    get_partial: Callable[[int], PartialMessage] | None = getattr(
        client.get_channel(channel_id), "get_partial_message", None
    )
    return get_partial(message_id) if get_partial is not None else None
