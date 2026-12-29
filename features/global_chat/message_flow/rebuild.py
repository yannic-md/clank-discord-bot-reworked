from discord import Client, HTTPException, NotFound

from core.db.repositories.global_chat.message_repository import MessageRecord, get_message
from core.enums.global_chat import MessageStatus
from features.global_chat.common.preferences import UserPreferences
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.sanitize import excerpt
from features.global_chat.common.server_profile import shown_invite, shown_server
from features.global_chat.common.stats import ServerStats, StatsService
from features.global_chat.config import AUTHOR_AVATAR_PIXELS, REPLY_EXCERPT_LENGTH
from features.global_chat.levels.experience import ExperienceService
from features.global_chat.message_flow.model import (
    ChatAuthor,
    ChatMessage,
    InviteCard,
    LinkCard,
    ReplyPreview,
    bot_identity,
    linked_media,
)


class Rebuilder:
    """Makes a `ChatMessage` out of what is stored about a message again - for an edit (the message is shown anew), for a
    message that was not finished before a restart, and for the preview of a reply."""

    def __init__(
        self,
        client: Client,
        registry: GuildRegistry,
        stats: StatsService,
        *,
        preferences: UserPreferences | None = None,
        experience: ExperienceService | None = None,
    ) -> None:
        """Create it with the parts that know the servers, their statistics and what users chose."""
        self._client: Client = client
        self._preferences: UserPreferences = preferences or UserPreferences()
        self._experience: ExperienceService = experience or ExperienceService()
        self._registry: GuildRegistry = registry
        self._stats: StatsService = stats

    async def author(self, user_id: int, *, fetch: bool = True) -> ChatAuthor:
        """Who a user is, as the chat shows them: from the cache, else (if `fetch`) from Discord, else a placeholder."""
        user = self._client.get_user(user_id)
        if user is None and fetch:
            try:
                user = await self._client.fetch_user(user_id)
            except NotFound, HTTPException:
                user = None

        level: int = self._experience.level_of(user_id)
        if user is None:
            return self._preferences.as_shown(ChatAuthor(user_id, "?", None, level=level))
        return self._preferences.as_shown(
            ChatAuthor(
                user.id,
                user.global_name or user.name,
                user.display_avatar.replace(size=AUTHOR_AVATAR_PIXELS, static_format="png").url,
                user.name,
                level=level,
            )
        )

    @staticmethod
    def preview(parent: MessageRecord, author_name: str) -> ReplyPreview:
        """The quote above an answer to `parent`, or the note that it is gone (deleted)."""
        if parent.status is MessageStatus.DELETED:
            return ReplyPreview(None, "")

        placeholder: str | None = None
        if parent.attachments:
            kind: str = str(parent.attachments[0].get("content_type") or "")
            placeholder = "image" if kind.startswith("image/") else "attachment"
        return ReplyPreview(author_name, excerpt(parent.content, REPLY_EXCERPT_LENGTH), placeholder)

    @staticmethod
    def media_urls(record: MessageRecord, *, uploaded_as_attachment: bool) -> tuple[str, ...]:
        """The media of a stored message as the layout refers to them: what was uploaded with the message is
        `attachment://<name>` where the message still has it (an edit) and its old address elsewhere (a resumed message)."""
        urls: list[str] = []
        for item in record.attachments or ():
            if item.get("source") == "link" and uploaded_as_attachment:
                continue  # an edit finds the media of its links anew
            if item.get("kind") == "file" and uploaded_as_attachment and item.get("filename"):
                urls.append(f"attachment://{item['filename']}")
            elif item.get("url"):
                urls.append(str(item["url"]))
        return tuple(urls)

    async def chat(
        self,
        record: MessageRecord,
        *,
        content: str | None = None,
        for_edit: bool = False,
        with_reply: bool = False,
        fetch: bool = True,
        extra_media: tuple[str, ...] = (),
        cards: tuple[LinkCard | InviteCard, ...] = (),
    ) -> ChatMessage:
        """The message again: with `content` instead of the stored text, with the quote of the message it
        answers if `with_reply` (that needs the database). `extra_media` and `cards` are shown as well."""
        author_id = record.author_id
        assert author_id is not None
        origin_config = self._registry.get(record.origin_guild_id) if record.origin_guild_id else None
        origin_stats: ServerStats | None = self._stats.get(record.origin_guild_id) if record.origin_guild_id else None

        reply: ReplyPreview | None = None
        if with_reply and record.reply_to_id is not None:
            parent: MessageRecord | None = await get_message(record.reply_to_id)
            if parent is None:
                reply = ReplyPreview(None, "")
            else:
                parent_author_id: int | None = parent.author_id
                name: str = (await self.author(parent_author_id, fetch=fetch)).name if parent_author_id else "?"
                reply = self.preview(parent, name)

        return ChatMessage(
            message_id=record.id,
            author=await self.author(author_id, fetch=fetch),
            content=record.content if content is None else content,
            origin=shown_server(origin_config, origin_stats),
            invite_url=shown_invite(origin_config, origin_stats),
            media_urls=self.media_urls(record, uploaded_as_attachment=for_edit) + extra_media,
            link_media=linked_media(record.attachments) + extra_media,
            reply=reply,
            cards=cards,
            bot=bot_identity(self._client.user),
        )
