from discord import (
    AllowedMentions,
    Guild,
    HTTPException,
    Member,
    Message,
    StageChannel,
    TextChannel,
    Thread,
    VoiceChannel,
)
from discord.abc import GuildChannel, Messageable
from discord.ui import View
from discord.utils import MISSING

from core.enums.language import SupportedLanguage
from features.misc.builder.channels import can_post_in
from features.misc.builder.interactive.draft import ItemDraft
from features.misc.builder.interactive.editor.render import final_component
from features.misc.builder.interactive.outgoing.payload import (
    OutgoingMessage,
    build_outgoing,
    container_view,
    rebuilt_embeds,
)
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.operations import snapshots, transfer

SendableChannel = TextChannel | VoiceChannel | StageChannel | Thread
"""The channels a template can be sent to."""


async def shown_message(
    requester: Requester, entry: LibraryEntry, *, member: Member, guild: Guild, channel: Messageable | GuildChannel | None
) -> OutgoingMessage | LibraryError:
    """The message a template makes for `member`, with its variables filled in for them - or why there is none."""
    payload = await snapshots.take_snapshot(requester, entry)
    if isinstance(payload, LibraryError):
        return payload

    message = build_outgoing(payload, member=member, guild=guild, channel=channel)
    return message if message is not None else LibraryError.TEMPLATE_EMPTY


def links_only(rows: list[list[dict[str, object]]]) -> View | None:
    """The buttons of a template - which hold links only, as `unsendable` made sure - as a view, or `None` if it has none."""
    view = View(timeout=None)
    for number, row in enumerate(rows):
        for stored in row:
            draft = ItemDraft.from_data(0, stored)
            if draft is not None and draft.is_link:
                item = final_component(draft)
                item.row = number
                view.add_item(item)
    return view if view.children else None


def unsendable(
    language: SupportedLanguage, record: service.StoredRecord, channel: GuildChannel | Thread, member: Member
) -> str | None:
    """Why the template cannot be sent to the channel by the member - or `None`."""
    if not can_post_in(channel, member):
        return lt(language, "send.no_access", channel=channel.mention)
    if transfer.has_interactive_items(record):
        return lt(language, "send.interactive")
    return None


async def send_template(
    language: SupportedLanguage, record: service.StoredRecord, channel: SendableChannel
) -> Message | str:
    """Send the template as it is - its variables stay as typed, as with the builders. The message that was sent - or the
    text of the problem, if it could not be sent."""
    payload = service.payload_of(record)
    try:
        if isinstance(payload, service.EmbedPayload):
            embeds = rebuilt_embeds(payload.embeds, lambda text: text)
            return await channel.send(
                content=payload.content or MISSING,
                embeds=embeds or MISSING,
                view=links_only(payload.rows) or MISSING,
                allowed_mentions=AllowedMentions.none(),
            )

        view = container_view(payload.components, lambda text: text)
        if view is None:
            return error_text(language, LibraryError.TEMPLATE_EMPTY)
        return await channel.send(view=view, allowed_mentions=AllowedMentions.none())
    except HTTPException:
        return lt(language, "send.failed", channel=channel.mention)
