import logging
from logging import Logger

from discord import ClientUser, DiscordException, Webhook

from features.global_chat.common.channels import WebhookChannel

logger: Logger = logging.getLogger("discord")

WEBHOOK_NAME: str = "Clank's Global-Chat"
"""The name of the webhook of the Global-Chat. Only a webhook of the bot with exactly this name is reused, so the
webhooks of the builders (which are found by owner alone) are never taken over - and never deleted with the chat."""

AVATAR_SIZE: int = 256
"""The size of the picture of the bot that the webhook gets (pixels - Discord shows it small)."""


async def _bot_avatar(bot_user: ClientUser) -> bytes | None:
    """The profile picture of the bot, to give it to a webhook; `None` if it cannot be loaded (then it is made without)."""
    try:
        return await bot_user.display_avatar.replace(size=AVATAR_SIZE, static_format="png").read()
    except DiscordException:
        logger.info("Could not load the profile picture of the bot for the Global-Chat webhook")
        return None


async def find_or_create_chat_webhook(channel: WebhookChannel, bot_user: ClientUser) -> Webhook:
    """The webhook of the bot named `WEBHOOK_NAME` in `channel` - created if there is none yet, with the profile picture of
    the bot (the name and picture a message has when it does not bring its own).

    The webhook must belong to the bot: only then it can send components. A webhook without a token (which Discord does
    not hand out for the webhooks of other applications) is of no use and not taken.

    Raises:
        Forbidden: The bot lacks `manage_webhooks` in the channel.
        HTTPException: Creating the webhook failed (code 30007 if the channel has 15 webhooks already).
    """
    for webhook in await channel.webhooks():
        creator = webhook.user
        if creator is None or creator.id != bot_user.id or not webhook.token:
            continue
        if webhook.name == WEBHOOK_NAME:
            return webhook

    return await channel.create_webhook(name=WEBHOOK_NAME, avatar=await _bot_avatar(bot_user), reason="Global-Chat setup")
