import logging
from collections.abc import Collection
from logging import Logger

from discord import ClientException, Guild, HTTPException, Message, Thread
from discord.abc import GuildChannel
from sqlalchemy.exc import SQLAlchemyError

from core.db.repositories.interactive_builder.interactive_item_repository import get_item, get_items, update_item_config
from features.misc.builder.channels import can_post_in
from features.misc.builder.interactive.models import FormConfig, ItemKind
from features.misc.builder.interactive.roles import bot_can_manage
from features.misc.builder.interactive.upkeep.feasibility import Possibilities, references, sort_out
from features.misc.builder.interactive.upkeep.presence import Presence, look_up_channel

logger: Logger = logging.getLogger("discord")


async def gather_possibilities(guild: Guild, items: Collection[tuple[str, dict[str, object]]]) -> Possibilities:
    """What the bot can do in `guild`, as far as the actions of these items (kind and stored config of each) depend on
    it: the roles it can hand out, the channels it can write in, the forms that exist."""
    me = guild.me
    refs = references(items)

    roles = {role_id: bot_can_manage(role, me) for role_id in refs.roles if (role := guild.get_role(role_id)) is not None}

    channels: dict[int, bool] = {}
    unsure: set[int] = set()
    for channel_id in refs.channels:
        presence, channel = await look_up_channel(guild.get_channel_or_thread, guild.fetch_channel, channel_id)
        if presence is Presence.UNKNOWN:
            unsure.add(channel_id)
        elif presence is Presence.HERE:
            channels[channel_id] = isinstance(channel, GuildChannel | Thread) and can_post_in(channel, me)

    forms = {
        form.id
        for form in await get_items(refs.forms)
        if form.kind == ItemKind.FORM.value
        and form.guild_id == guild.id
        and FormConfig.from_data(form.config_data).questions
    }
    return Possibilities(roles=roles, channels=channels, forms=forms, unsure_channels=unsure)


def can_delete(guild: Guild, message: Message | None) -> bool:
    """Whether the bot can delete `message`: its own messages always, those of others with the permission for it. A
    message that is not known counts as deletable: nothing says otherwise."""
    if message is None:
        return True
    if message.author.id == guild.me.id:
        return True

    channel = message.channel
    if not isinstance(channel, GuildChannel | Thread):
        return True
    try:
        return channel.permissions_for(guild.me).manage_messages
    except ClientException:  # a thread whose parent channel is not known: nothing says it cannot
        return True


async def drop_impossible_actions(guild: Guild, item_id: int, message: Message | None) -> bool:
    """Take the actions that cannot be carried out any more out of the item `item_id` (a button, a dropdown or a form of
    `guild`; `message` is the one it sits on, if known) - judged by what the bot can do right now. Returns whether
    anything was taken out.

    Never fails: it runs after the person who clicked has been answered, and a cleanup that did not work out is
    only worth a line in the log - the next click that meets the problem tries again."""
    try:
        record = await get_item(item_id)  # read again: it may have been changed since the click began
        if record is None or record.guild_id != guild.id or guild.me is None:
            return False

        facts = await gather_possibilities(guild, [(record.kind, record.config_data)])
        outcome = sort_out(record.kind, record.config_data, facts, can_delete=can_delete(guild, message))
        if outcome is None:
            return False

        data, taken = outcome
        await update_item_config(record.id, data)
    except SQLAlchemyError, HTTPException, OSError:
        logger.warning("Could not sort out the actions of interactive item %d.", item_id, exc_info=True)
        return False

    logger.info(
        "Interactive item %d: %d actions that could not be carried out any more were sorted out, "
        "%d deleted roles were taken out of actions.",
        item_id,
        taken.actions,
        taken.roles,
    )
    return True
