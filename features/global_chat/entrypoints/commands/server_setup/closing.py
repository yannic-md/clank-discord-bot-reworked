from collections.abc import Awaitable, Callable
from datetime import datetime

from discord import Interaction

from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.channel.closure import (
    ClosureError,
    announce_lock,
    announce_unlock,
    closing_until,
    closure_text,
    opening_at,
    overwrites_lock,
)
from features.global_chat.channel.closure_confirm import OverwriteView, overwrite_text
from features.global_chat.common.ids import utc_now
from features.global_chat.common.registry import GuildConfig
from features.global_chat.config import CLOSURE_MAX_DAYS
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import ToggleOutcome


async def toggle(
    interaction: Interaction,
    *,
    opened: bool,
    when: str | None,
    reason: str | None,
    answer: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Open or close the chat, answer the admin and post a short notice in the chat channel.

    `when` is what the admin typed for the time: how long the chat stays closed, or when it opens. If that would replace
    a lock that exists, the admin is asked first (the answer is then given by the buttons under the question).
    `answer` shows what came of it - by default a message only the admin sees.
    """
    guild_id = interaction.guild_id
    assert guild_id is not None

    language: SupportedLanguage = await get_language(interaction)

    async def say(said: str) -> None:
        if answer is None:
            await interaction.response.send_message(said, ephemeral=True)
        else:
            await answer(said)

    until: datetime | None = None
    if when is not None:
        try:
            now: datetime = utc_now()
            until = opening_at(when, now) if opened else closing_until(when, now)
        except ClosureError as error:
            text: str = translate(language, f"global_chat.setup.closure.{error.problem.value}", limit=CLOSURE_MAX_DAYS)
            await say(text)
            return

    existing: GuildConfig | None = get_runtime().registry.get(guild_id)
    if existing is not None and overwrites_lock(existing, opened=opened, until=until, reason=reason):

        async def overwrite() -> str:
            return await change(interaction, language, opened=opened, until=until, reason=reason)

        await interaction.response.send_message(
            overwrite_text(language, until=until, reason=reason),
            view=OverwriteView(interaction, language, overwrite),
            ephemeral=True,
        )
        return

    await say(await change(interaction, language, opened=opened, until=until, reason=reason))


async def change(
    interaction: Interaction, language: SupportedLanguage, *, opened: bool, until: datetime | None, reason: str | None
) -> str:
    """Open or close the chat, post the message in its channel and return the answer to the admin."""
    guild_id = interaction.guild_id
    assert guild_id is not None

    outcome, config = await setup_service.set_open(get_runtime(), guild_id, opened=opened, until=until, reason=reason)
    action: str = "open" if opened else "close"

    if outcome is ToggleOutcome.NOT_CONNECTED:
        return translate(language, "global_chat.setup.not_connected")
    if outcome is ToggleOutcome.BROKEN:
        return translate(language, "global_chat.setup.broken")
    if outcome is ToggleOutcome.UNCHANGED:
        return translate(language, f"global_chat.setup.{action}.unchanged")
    return await announce(interaction, language, outcome, config, reason)


async def announce(
    interaction: Interaction,
    language: SupportedLanguage,
    outcome: ToggleOutcome,
    config: GuildConfig | None,
    reason: str | None,
) -> str:
    """The answer to the admin for a chat that was opened, closed or scheduled - and the message in the chat channel (in
    the language of the server): a closed chat is announced with a pinned message that says by whom, why and until
    when, an opened one with a message that says who lifted it (and why, if the admin said)."""
    closed: bool = config is not None and config.status is GuildStatus.CLOSED
    until: datetime | None = config.closed_until if config is not None and closed else None
    shown: str | None = (config.closed_reason if config is not None else None) if closed else reason

    if outcome is ToggleOutcome.SCHEDULED:
        key: str = "open.scheduled"
    elif closed:
        key = "close.success_until" if until is not None else "close.success"
    else:
        key = "open.success"

    if config is not None:
        runtime: GlobalChatRuntime = get_runtime()
        if closed:
            await announce_lock(interaction.client, runtime.registry, config, interaction.user, shown)
        else:
            await announce_unlock(interaction.client, config, interaction.user, reason)
    return closure_text(language, f"global_chat.setup.{key}", until=until, reason=shown)
