import logging
from logging import Logger

from discord import HTTPException, Webhook

from core.db.repositories.global_chat.guild_repository import (
    set_guild_description,
    set_guild_invite_public,
    set_guild_webhook_identity,
)
from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.server_profile import DescriptionProblem, description_problem, normalise_description
from features.global_chat.runtime import GlobalChatRuntime
from features.global_chat.setup.chat_webhook import give_identity
from features.global_chat.setup.webhook_identity import IdentityProblem, WebhookIdentity

logger: Logger = logging.getLogger("discord")


async def write_description(runtime: GlobalChatRuntime, guild_id: int, text: str, user_id: int) -> DescriptionProblem | None:
    """Store what a server says about itself, or say why it cannot be used. An empty text is stored as that: the server
    wants no description, not that of Discord either. `user_id` is who wrote it - the checks of the texts of the chat look
    at it like at a message of them."""
    description: str = normalise_description(text)
    if description:
        problem: DescriptionProblem | None = description_problem(description)
        if problem is not None:
            return problem
        for check in runtime.actions.text_checks:
            if await check(description, user_id) is not None:
                return DescriptionProblem.BLOCKED

    await set_guild_description(guild_id, description)
    runtime.registry.set_description(guild_id, description)
    return None


async def choose_invite(runtime: GlobalChatRuntime, guild_id: int, public: bool) -> None:
    """Store whether the other servers get the invite of a server."""
    await set_guild_invite_public(guild_id, public)
    runtime.registry.set_invite_public(guild_id, public)


async def change_identity(
    runtime: GlobalChatRuntime, config: GuildConfig, identity: WebhookIdentity
) -> IdentityProblem | None:
    """Give the webhook of a server's chat the name and picture of `identity` and store them - `REFUSED` if Discord does
    not take the change (nothing is stored then)."""
    bot_user = runtime.client.user
    assert bot_user is not None
    webhook: Webhook = Webhook.partial(config.webhook_id, config.webhook_token, client=runtime.client)
    try:
        await give_identity(webhook, identity, bot_user)
    except HTTPException:
        logger.info("Discord did not change the Global-Chat webhook of server %s", config.guild_id)
        return IdentityProblem.REFUSED

    await set_guild_webhook_identity(config.guild_id, identity.name, identity.avatar)
    runtime.registry.set_webhook_name(config.guild_id, identity.name)
    return None
