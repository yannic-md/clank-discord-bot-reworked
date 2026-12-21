from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from discord import Interaction
from discord.app_commands import Choice

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.ids import utc_now
from features.global_chat.common.sanitize import shorten
from features.global_chat.config import CHOICE_DATE_FORMAT, CHOICE_RELATIVE_HOURS, CHOICE_TIMEZONE
from features.global_chat.message_flow.lookup import CopyLookup, JumpLink, parse_jump_link
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.runtime import get_runtime

MAX_CHOICE_NAME: int = 100
MAX_DATABASE_ID: int = 2**63 - 1  # a bigger number is no ID of anything (and the database could not even be asked)


async def _message_of_copy(guild_id: int, copy_id: int) -> MessageRecord | None:
    """The message that the copy with this Discord message ID on this server belongs to - as it is by now (the store knows
    whether it is on all servers already)."""
    store: MessageStore = get_runtime().store
    found: CopyLookup = await store.message_by_copy(guild_id, copy_id)
    message = found.message
    return await store.message(message.id) if message is not None else None


async def find_message(guild_id: int | None, text: str) -> MessageRecord | None:
    """The message a user named: a link to a copy of it ("Copy Message Link", on any server), the ID that a copy of it has
    on their server (what "Copy Message ID" gives them there, and what the autocomplete shows) - or, if there is no such
    copy, the ID of the message itself."""
    text = text.strip()
    link: JumpLink | None = parse_jump_link(text)
    if link is not None:
        if max(link.guild_id, link.message_id) > MAX_DATABASE_ID:
            return None
        return await _message_of_copy(link.guild_id, link.message_id)

    if not text.isdigit() or int(text) > MAX_DATABASE_ID:
        return None
    identifier: int = int(text)
    if guild_id is not None and (copy := await _message_of_copy(guild_id, identifier)) is not None:
        return copy
    return await get_runtime().store.message(identifier)


def when_text(language: SupportedLanguage, created_at: datetime, now: datetime) -> str:
    """When a message was written, for the list of an autocomplete: "Vor 12 Minuten" / "Vor 3 Stunden" - and from
    `CHOICE_RELATIVE_HOURS` hours on the day and the time (`21.12.2026 14:05`, in `CHOICE_TIMEZONE`). Both are naive UTC."""
    minutes: int = max(0, int((now - created_at).total_seconds() // 60))
    if minutes < 1:
        return translate(language, "global_chat.actions.age.now")
    if minutes < 60:
        return translate(language, "global_chat.actions.age.minutes", count=minutes)
    if minutes < CHOICE_RELATIVE_HOURS * 60:
        return translate(language, "global_chat.actions.age.hours", count=minutes // 60)
    return created_at.replace(tzinfo=UTC).astimezone(ZoneInfo(CHOICE_TIMEZONE)).strftime(CHOICE_DATE_FORMAT)


async def choices_for(interaction: Interaction, current: str, *, editable_only: bool) -> list[Choice[str]]:
    """The messages for an autocomplete: their age and the first words, filtered by what the user typed."""
    records: list[MessageRecord] = await get_runtime().actions.choices(interaction.user.id, editable_only=editable_only)
    language: SupportedLanguage = await get_language(interaction)

    # the ID is the one the message has on THIS server (what a user copies there); the message itself has another one
    guild_id: int | None = interaction.guild_id
    copies: dict[int, int] = (
        await get_runtime().store.copy_ids(guild_id, [record.id for record in records]) if guild_id is not None else {}
    )

    link: JumpLink | None = parse_jump_link(current)  # a pasted message link finds its message by the ID in it
    needle: str = str(link.message_id) if link is not None else current.strip()

    now: datetime = utc_now()
    choices: list[Choice[str]] = []
    for record in records:
        text: str = " ".join(record.content.split()) or translate(language, "global_chat.actions.no_text")
        shown_id: int = copies.get(record.id, record.id)
        if current and current.lower() not in text.lower() and needle not in str(shown_id):
            continue

        # the text gives way, never the time and the ID behind it
        when: str = when_text(language, record.created_at, now)
        detail: str = (
            translate(language, "global_chat.actions.detail.sending")  # a message that is on its way has no ID to copy yet
            if record.status is MessageStatus.PENDING
            else translate(language, "global_chat.actions.detail.id", id=shown_id)
        )
        around: str = translate(language, "global_chat.actions.choice", text="", when=when, detail=detail)
        label: str = translate(
            language,
            "global_chat.actions.choice",
            text=shorten(text, max(MAX_CHOICE_NAME - len(around), 1)),
            when=when,
            detail=detail,
        )
        choices.append(Choice(name=label, value=str(record.id)))
    return choices
