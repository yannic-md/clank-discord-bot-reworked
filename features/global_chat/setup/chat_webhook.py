import logging
from logging import Logger

from discord import ClientUser, DiscordException, HTTPException, Webhook
from discord.utils import MISSING

from features.global_chat.common.channels import WebhookChannel
from features.global_chat.setup.webhook_identity import WebhookIdentity

logger: Logger = logging.getLogger("discord")

WEBHOOK_NAME: str = "Clank's Global-Chat"
"""The name the webhook of the Global-Chat has unless the server gave it another one. A webhook of the bot is only taken
over if it has this name or is the one the chat had before, so the webhooks of the builders (which are found by owner
alone) are never taken over - and never deleted with the chat."""

AVATAR_SIZE: int = 256
"""The size of the picture of the bot that the webhook gets (pixels - Discord shows it small)."""


async def _bot_avatar(bot_user: ClientUser) -> bytes | None:
    """The profile picture of the bot, to give it to a webhook; `None` if it cannot be loaded (then it is made without)."""
    try:
        return await bot_user.display_avatar.replace(size=AVATAR_SIZE, static_format="png").read()
    except DiscordException:
        logger.info("Could not load the profile picture of the bot for the Global-Chat webhook")
        return None


async def give_identity(webhook: Webhook, identity: WebhookIdentity, bot_user: ClientUser) -> Webhook:
    """Give the webhook of a chat the name and the picture of `identity` - those of the bot where it has none. Returns
    the webhook as it is afterwards.

    Raises:
        HTTPException: Discord did not take the change (or the webhook is gone).
    """
    avatar: bytes | None = identity.avatar or await _bot_avatar(bot_user)
    return await webhook.edit(
        name=identity.name or WEBHOOK_NAME,
        avatar=MISSING if avatar is None else avatar,
        reason="Global-Chat profile",
        prefer_auth=False,  # (with its token: no permission is needed)
    )


async def complete_identity(webhook: Webhook, identity: WebhookIdentity, bot_user: ClientUser) -> Webhook:
    """A webhook without any picture gets the name and the picture it is meant to have (see `give_identity`), any other
    one stays as it is. Returns the webhook as it is afterwards - the old one if Discord does not take the change."""
    if webhook.avatar is not None:
        return webhook
    try:
        return await give_identity(webhook, identity, bot_user)
    except HTTPException:
        logger.info("Discord did not give the Global-Chat webhook %s its picture", webhook.id)
        return webhook


async def find_or_create_chat_webhook(
    channel: WebhookChannel,
    bot_user: ClientUser,
    *,
    known_id: int | None = None,
    identity: WebhookIdentity | None = None,
) -> Webhook:
    """The webhook of the chat in `channel`: the one it had before (`known_id`, however it is called now), else one of the
    bot named `WEBHOOK_NAME`, else a new one. A webhook that was not the chat's before gets the name and picture of
    `identity` (those of the bot where it has none) - and so does the chat's own one if it has no picture at all.

    The webhook must belong to the bot: only then it can send components. A webhook without a token (which Discord does
    not hand out for the webhooks of other applications) is of no use and not taken.

    Raises:
        Forbidden: The bot lacks `manage_webhooks` in the channel.
        HTTPException: Creating the webhook failed (code 30007 if the channel has 15 webhooks already).
    """
    wanted: WebhookIdentity = identity or WebhookIdentity()
    own: list[Webhook] = [
        webhook
        for webhook in await channel.webhooks()
        if webhook.user is not None and webhook.user.id == bot_user.id and webhook.token
    ]
    for webhook in own:
        if webhook.id == known_id:
            await complete_identity(webhook, wanted, bot_user)
            return webhook
    for webhook in own:
        if webhook.name == WEBHOOK_NAME:
            if wanted != WebhookIdentity():
                await give_identity(webhook, wanted, bot_user)
            else:
                await complete_identity(webhook, wanted, bot_user)
            return webhook

    avatar: bytes | None = wanted.avatar or await _bot_avatar(bot_user)
    return await channel.create_webhook(name=wanted.name or WEBHOOK_NAME, avatar=avatar, reason="Global-Chat setup")
