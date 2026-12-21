from discord import Message

from core.db.repositories.global_chat.message_repository import MessageRecord
from features.global_chat.common.registry import GuildConfig
from features.global_chat.message_flow.lookup import LookupStatus
from features.global_chat.message_flow.model import ReplyPreview
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.message_flow.rebuild import Rebuilder
from features.global_chat.message_flow.store import MessageStore


class ReplyResolver:
    """Build step that finds the message a reply answers, so every server can show what it is an answer to.

    The user replies to a *copy* on their own server: the copy's Discord ID is resolved to the Global-Chat message behind it.
    A reply to something that is no Global-Chat message (a local message in the channel) just has no quote.
    """

    def __init__(self, store: MessageStore, rebuilder: Rebuilder) -> None:
        """Create it with the store that knows the copies."""
        self._store: MessageStore = store
        self._rebuilder: Rebuilder = rebuilder

    async def step(self, message: Message, config: GuildConfig, draft: Draft) -> None:
        """Add the quote of the answered message to the draft."""
        reference = message.reference
        if reference is None or reference.message_id is None:
            return

        lookup = await self._store.message_by_copy(config.guild_id, reference.message_id)
        if lookup.status is LookupStatus.TOO_OLD:
            draft.reply = ReplyPreview(None, "")
            return
        parent: MessageRecord | None = lookup.message
        if parent is None:
            return

        draft.reply_to_id = parent.id
        # the name is the one of the user who wrote the message (the author of the copy is the webhook, not the user)
        author_id: int | None = parent.author_id
        name: str | None = (await self._rebuilder.author(author_id)).name if author_id is not None else None

        draft.reply = self._rebuilder.preview(parent, name or "Global-Chat")
