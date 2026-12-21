import logging
from logging import Logger

from features.global_chat.common.registry import GuildConfig
from features.global_chat.runtime import GlobalChatRuntime, get_runtime

logger: Logger = logging.getLogger("discord")


async def after_setup(
    guild_name: str,
    channel: object,
    config: GuildConfig,
    *,
    first_time: bool,
    moved: bool = False,
    announce: bool = True,
) -> None:
    """What follows a successful setup: a new server reads an introduction (pinned in its channel) and - if its admin
    wants that - is announced to all servers, and the channel gets the description of the bot - unless it has one
    already (in a channel the chat just came to) or the server wrote its own before (a repaired chat). Whatever fails
    here does not undo the setup."""
    runtime: GlobalChatRuntime = get_runtime()
    # noinspection PyBroadException
    try:
        if first_time:
            await runtime.welcome.introduce(channel, config.language)  # type: ignore[arg-type]
            if announce:
                await runtime.welcome.announce(config, guild_name)
        await runtime.topic.refresh(config, new_channel=first_time or moved)
    except Exception:
        logger.exception("The Global-Chat could not finish the setup of server %s", config.guild_id)
