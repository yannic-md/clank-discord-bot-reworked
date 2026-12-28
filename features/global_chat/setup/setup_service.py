import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from logging import Logger
from typing import TYPE_CHECKING

from discord import Client, Forbidden, Guild, HTTPException, NotFound, Thread, Webhook

from core.db.repositories.global_chat.departure_repository import record_departure
from core.db.repositories.global_chat.guild_repository import (
    GuildRecord,
    delete_guild,
    get_guild,
    get_guild_webhook_avatar,
    save_guild,
    set_guild_status,
)
from core.db.repositories.language.guild_language_repository import get_guild_language
from core.discord_api.limits import MAX_WEBHOOK_COUNT
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from features.global_chat.channel.closure import announce_unlock, unpin_lock_message
from features.global_chat.common.channels import ChatChannel, WebhookChannel, is_chat_channel, webhook_channel_of
from features.global_chat.common.ids import utc_now
from features.global_chat.common.permissions import SETUP_PERMISSIONS, missing_permissions, required_permissions
from features.global_chat.common.registry import GuildConfig
from features.global_chat.setup.chat_webhook import find_or_create_chat_webhook
from features.global_chat.setup.invites import ensure_invite
from features.global_chat.setup.webhook_identity import WebhookIdentity
from features.misc.builder.webhook import WEBHOOK_LIMIT_ERROR_CODE

if TYPE_CHECKING:  # pragma: no cover  (the runtime imports this module: the import is only for the types)
    from features.global_chat.runtime import GlobalChatRuntime

logger: Logger = logging.getLogger("discord")

WEBHOOK_LIMIT: int = MAX_WEBHOOK_COUNT


class SetupOutcome(StrEnum):
    """How `set_up` ended."""

    DONE = "done"
    UNSUPPORTED_CHANNEL = "unsupported_channel"
    MISSING_PERMISSIONS = "missing_permissions"
    BLOCKED = "blocked"
    WEBHOOK_FORBIDDEN = "webhook_forbidden"
    WEBHOOK_LIMIT = "webhook_limit"


@dataclass(frozen=True, slots=True)
class SetupResult:
    """What the setup of a server came to - everything the answer to the admin needs."""

    outcome: SetupOutcome
    config: GuildConfig | None = None
    first_time: bool = False
    """The server was not connected before (it gets a welcome message)."""
    moved: bool = False
    """The server had a Global-Chat in another channel, which is replaced."""
    missing: tuple[str, ...] = ()
    """The permissions the bot lacks (for `MISSING_PERMISSIONS`)."""
    required: tuple[str, ...] = SETUP_PERMISSIONS
    """The permissions the bot needs in that channel (a thread needs other ones than a channel)."""
    thread_locked: bool = False
    """The chat runs in a thread that is locked: nothing is delivered to it until it is unlocked."""
    reason: str | None = None
    """Why a server is not allowed to join (for `BLOCKED`)."""


async def _delete_webhook(client: Client, config: GuildConfig) -> None:
    """Remove the webhook of a chat that was moved - best effort: it may be gone or the permission may be gone."""
    try:
        await Webhook.partial(config.webhook_id, config.webhook_token, client=client).delete(reason="Global-Chat moved")
    except Forbidden, HTTPException:
        logger.info("Could not delete the old Global-Chat webhook of server %s", config.guild_id)


async def resolve_channel(guild: Guild, channel: object) -> object:
    """The real channel behind what a command received: a channel or thread that a command option names can arrive as a
    reduced stand-in, which is looked up (an archived thread is fetched from Discord)."""
    if channel is None or is_chat_channel(channel):
        return channel

    channel_id: object = getattr(channel, "id", None)
    if not isinstance(channel_id, int):
        return channel

    found = guild.get_channel_or_thread(channel_id)
    if found is not None:
        return found
    try:
        return await guild.fetch_channel(channel_id)
    except NotFound, Forbidden, HTTPException:
        return channel


async def _open_thread(thread: Thread) -> Thread:
    """Make a thread ready for the chat: unarchive it and make the bot a member of it. A locked thread is left as it is
    (only a moderator can unarchive it); what the bot may not do is no reason to refuse the setup."""
    if thread.locked:
        return thread

    try:
        if thread.archived:
            thread = await thread.edit(archived=False, reason="Global-Chat setup")
        if thread.me is None:
            await thread.join()
    except Forbidden, HTTPException:
        logger.info("Could not open the thread %s for the Global-Chat", thread.id)
    return thread


async def set_up(runtime: GlobalChatRuntime, guild: Guild, channel: object) -> SetupResult:
    """Connect `channel` of `guild` to the Global-Chat - or move the chat there, or repair it.

    Checks everything up front (the channel, the permissions of the bot, whether the server may join), then finds or makes
    the webhook and the permanent invite and stores the result. The old webhook of a chat that is moved is deleted. The
    welcome message of a new server is not part of this (see `first_time`).

    The chat can run in a thread (also a post of a forum): the webhook then belongs to the channel of the thread and sends
    into the thread. An archived thread is unarchived.
    """
    channel = await resolve_channel(guild, channel)
    if not is_chat_channel(channel):
        return SetupResult(SetupOutcome.UNSUPPORTED_CHANNEL)
    chat_channel: ChatChannel = channel
    webhook_channel: WebhookChannel = webhook_channel_of(chat_channel)

    missing: list[str] = missing_permissions(chat_channel, guild.me)
    if missing:
        return SetupResult(
            SetupOutcome.MISSING_PERMISSIONS, missing=tuple(missing), required=required_permissions(chat_channel)
        )

    for blocker in runtime.setup_blockers:
        reason: str | None = await blocker(guild)
        if reason is not None:
            return SetupResult(SetupOutcome.BLOCKED, reason=reason)

    bot_user = runtime.client.user
    assert bot_user is not None
    previous: GuildConfig | None = runtime.registry.get(guild.id)
    identity: WebhookIdentity = WebhookIdentity()
    if previous is not None:
        identity = WebhookIdentity(previous.webhook_name, await get_guild_webhook_avatar(guild.id))
    try:
        webhook: Webhook = await find_or_create_chat_webhook(
            webhook_channel,
            bot_user,
            known_id=previous.webhook_id if previous is not None else None,
            identity=identity,
        )
    except Forbidden:
        return SetupResult(SetupOutcome.WEBHOOK_FORBIDDEN)
    except HTTPException as error:
        if error.code == WEBHOOK_LIMIT_ERROR_CODE:
            return SetupResult(SetupOutcome.WEBHOOK_LIMIT)
        raise

    if previous is not None:
        await unpin_lock_message(runtime.client, previous)  # (setting the chat up opens it)
    invite_code: str | None = await ensure_invite(
        runtime.client, webhook_channel, previous.invite_code if previous is not None else None
    )
    moved: bool = previous is not None and previous.channel_id != chat_channel.id

    thread: Thread | None = await _open_thread(chat_channel) if isinstance(chat_channel, Thread) else None
    webhook_token = webhook.token
    assert webhook_token is not None  # `find_or_create_chat_webhook` only gives webhooks that have one
    parent_id: int | None = webhook_channel.id if thread is not None else None
    await save_guild(guild.id, chat_channel.id, webhook.id, webhook_token, invite_code, parent_id)
    record: GuildRecord | None = await get_guild(guild.id)
    assert record is not None  # it was just stored

    language: SupportedLanguage = await get_guild_language(guild.id)
    config: GuildConfig = runtime.registry.put(record, language)
    runtime.threads.track(config, thread)
    config = runtime.registry.get(guild.id) or config  # (the lock of the thread is part of it now)
    runtime.server_connected(guild)
    await runtime.stats.load_description(guild.id)  # (before the announcement, which shows it)

    # The old webhook goes last: Discord reports its deletion (`on_webhooks_update`), and by then the chat must be where it
    # is now - else that report would find the old channel still connected and break the server (a thread of the same
    # channel uses the same webhook: nothing to delete then).
    if previous is not None and moved and previous.webhook_id != webhook.id:
        await _delete_webhook(runtime.client, previous)
    return SetupResult(
        SetupOutcome.DONE,
        config=config,
        first_time=previous is None,
        moved=moved,
        required=required_permissions(chat_channel),
        thread_locked=config.thread_locked,
    )


async def remove(runtime: GlobalChatRuntime, guild_id: int) -> bool:
    """Take a server out of the Global-Chat: its webhook is deleted and nothing is sent to it any more.

    Returns `False` if the server was not connected. When it comes back, the time it left decides whether it is announced
    as a new server again (see `WelcomeService.is_news`).
    """
    config: GuildConfig | None = runtime.registry.remove(guild_id)
    if config is None:
        return False

    runtime.server_disconnected(guild_id)
    await delete_guild(guild_id)
    await record_departure(guild_id)
    await _delete_webhook(runtime.client, config)
    return True


class ToggleOutcome(StrEnum):
    """How `set_open` ended."""

    CHANGED = "changed"
    UNCHANGED = "unchanged"
    NOT_CONNECTED = "not_connected"
    BROKEN = "broken"
    UPDATED = "updated"
    """The chat was closed already; for how long (or why) it is was changed."""
    SCHEDULED = "scheduled"
    """The chat is closed and stays so; it opens at the time that was given."""


async def _keep_closed(
    runtime: GlobalChatRuntime,
    config: GuildConfig,
    outcome: ToggleOutcome,
    until: datetime | None,
    reason: str | None,
) -> tuple[ToggleOutcome, GuildConfig | None]:
    """Close the chat (or keep it closed) until `until` - `None` for until the admins open it - saying `reason`."""
    changed: GuildConfig | None = runtime.registry.set_status(
        config.guild_id,
        GuildStatus.CLOSED,
        closed_until=until,
        closed_reason=reason,
        closed_message_id=config.closed_message_id,  # (the message that says so is replaced when the new one is posted)
    )
    await set_guild_status(config.guild_id, GuildStatus.CLOSED, closed_until=until, closed_reason=reason)
    return outcome, changed


async def set_open(
    runtime: GlobalChatRuntime,
    guild_id: int,
    *,
    opened: bool,
    until: datetime | None = None,
    reason: str | None = None,
) -> tuple[ToggleOutcome, GuildConfig | None]:
    """Open or close the Global-Chat of a server (the admins' switch, `/global-chat-setup`).

    A closed server neither sends nor receives. A broken server cannot be opened: it has to be set up again first.

    Closing can name a time (`until`, naive UTC) when the chat opens again by itself and a `reason`. Opening a closed chat
    *with* a time does not open it now: it stays closed and opens then (`SCHEDULED`); closing a chat that is closed already
    changes its time and reason (`UPDATED`) if there are new ones. Without a time, opening is immediate. Whatever is not
    given stays as it was; an open chat is left alone by an opening.
    """
    config: GuildConfig | None = runtime.registry.get(guild_id)
    if config is None:
        return ToggleOutcome.NOT_CONNECTED, None
    if config.status is GuildStatus.BROKEN:
        return ToggleOutcome.BROKEN, config

    kept_reason: str | None = reason if reason is not None else config.closed_reason
    if opened:
        if config.status is GuildStatus.ACTIVE:
            return ToggleOutcome.UNCHANGED, config
        if until is not None:
            return await _keep_closed(runtime, config, ToggleOutcome.SCHEDULED, until, kept_reason)

        await unpin_lock_message(runtime.client, config)
        opened_config: GuildConfig | None = runtime.registry.set_status(guild_id, GuildStatus.ACTIVE)
        await set_guild_status(guild_id, GuildStatus.ACTIVE)
        return ToggleOutcome.CHANGED, opened_config

    if config.status is GuildStatus.CLOSED:
        if until is None and reason is None:
            return ToggleOutcome.UNCHANGED, config
        return await _keep_closed(
            runtime, config, ToggleOutcome.UPDATED, until if until is not None else config.closed_until, kept_reason
        )
    return await _keep_closed(runtime, config, ToggleOutcome.CHANGED, until, reason)


async def reopen_due(runtime: GlobalChatRuntime, now: datetime | None = None) -> int:
    """Open the chats whose time has come (they were closed for a while) and tell their channels. Returns how many opened."""
    moment: datetime = now or utc_now()
    due: list[GuildConfig] = [
        config
        for config in runtime.registry.all()
        if config.status is GuildStatus.CLOSED and config.closed_until is not None and config.closed_until <= moment
    ]
    for config in due:
        outcome, opened = await set_open(runtime, config.guild_id, opened=True)
        if outcome is ToggleOutcome.CHANGED and opened is not None:
            await announce_unlock(runtime.client, opened, None, None)
    return len(due)
