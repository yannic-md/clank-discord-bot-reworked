import logging
from logging import Logger

from discord import (
    AllowedMentions,
    ButtonStyle,
    Client,
    Colour,
    Forbidden,
    HTTPException,
    Message,
    SeparatorSpacing,
)
from discord.abc import Messageable
from discord.ui import (
    ActionRow,
    Button,
    Container,
    LayoutView,
    MediaGallery,
    Section,
    Separator,
    TextDisplay,
    Thumbnail,
)

from core.db.repositories.global_chat.departure_repository import Departure, get_departure
from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus, MessageType, QueuePriority
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from core.setup.dotenv import SUPPORT_SERVER_URL
from features.global_chat.common.banner import banner_gallery
from features.global_chat.common.ids import new_message_id, utc_now
from features.global_chat.common.permissions import bot_invite_url
from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.sanitize import neutralise_mentions, shorten
from features.global_chat.common.server_profile import shown_invite, shown_server
from features.global_chat.common.stats import ServerStats, StatsService
from features.global_chat.config import INTRO_ACCENT_COLOUR, WELCOME_ACCENT_COLOUR, WELCOME_AWAY_HOURS
from features.global_chat.delivery.engine import DeliveryQueue
from features.global_chat.delivery.jobs import Batch, DeliveryAction, DeliveryJob
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.message_flow.store import MessageStore
from features.misc.builder.formatting import format_number
from features.misc.builder.tasks import run_in_background

logger: Logger = logging.getLogger("discord")

DESCRIPTION_LIMIT: int = 300
"""Characters of the description of the new server that are shown."""

BLANK_LINE: str = "\u2800"
"""A character that is drawn as nothing (a braille pattern without dots): a line of it is a blank line that stays."""


def welcome_message(
    language: SupportedLanguage, stats: ServerStats | None, name: str, join_url: str | None
) -> OutgoingMessage:
    """The message that tells every server about a new one: a greeting, the name and the number of members of the newcomer
    (without its bots), its picture beside it, its description if it has one and - below a line - a button to join the
    server (if it has an invite) - in the language of the server that receives it."""
    # The name is shown as code, which no markdown or mention in it can break out of - only a backtick can end it.
    shown_name: str = name.replace("`", "'")
    lines: list[str] = [
        translate(language, "global_chat.welcome.title"),
        translate(language, "global_chat.welcome.text"),
        "",
        translate(
            language,
            "global_chat.welcome.name",
            branch="┏" if stats is not None else "┗",
            server=shown_name,
        ),
    ]
    if stats is not None:
        people: int = max(0, stats.member_count - (stats.bot_count or 0))
        lines.append(translate(language, "global_chat.welcome.members", members=format_number(language, people)))
        if stats.description:
            quote: str = " ".join(neutralise_mentions(shorten(stats.description, DESCRIPTION_LIMIT)).split())
            lines.extend(("", translate(language, "global_chat.welcome.description", text=quote)))

    if join_url:
        # A separator has the same room above and below it, so the room above it is made by a line of its own that shows
        # nothing (the blank character is not white space, which Discord would cut off).
        lines.append(BLANK_LINE)

    container: Container = Container(accent_colour=Colour(WELCOME_ACCENT_COLOUR))
    text: TextDisplay = TextDisplay("\n".join(lines))
    if stats is not None and stats.icon_url:
        container.add_item(Section(text, accessory=Thumbnail(stats.icon_url)))
    else:
        container.add_item(text)

    if join_url:
        row: ActionRow = ActionRow()
        row.add_item(
            Button(style=ButtonStyle.link, label=translate(language, "global_chat.message.join"), emoji="📍", url=join_url)
        )
        container.add_item(Separator())
        container.add_item(row)

    view: LayoutView = LayoutView(timeout=None)
    view.add_item(container)
    return OutgoingMessage(view=view)


def intro_view(language: SupportedLanguage, bot_url: str) -> LayoutView:
    """What a server that just joined reads in its own channel: what the Global-Chat is, how it is moderated and buttons to
    add the bot and to visit the support server (if `SUPPORT_SERVER_URL` is set) and, if `BANNER_URL` is set, a picture."""
    container: Container = Container(accent_colour=Colour(INTRO_ACCENT_COLOUR))
    container.add_item(TextDisplay(translate(language, "global_chat.welcome.intro.title")))
    container.add_item(TextDisplay(translate(language, "global_chat.welcome.intro.text")))
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    banner: MediaGallery | None = banner_gallery(language)
    if banner is not None:
        container.add_item(banner)

    row: ActionRow = ActionRow()
    row.add_item(
        Button(style=ButtonStyle.link, label=translate(language, "global_chat.welcome.invite_bot"), emoji="🤖", url=bot_url)
    )
    if SUPPORT_SERVER_URL:  # (it is set in the `.env`; without it there is no support server to point to)
        row.add_item(
            Button(
                style=ButtonStyle.link,
                label=translate(language, "global_chat.welcome.support"),
                emoji="🚑",
                url=SUPPORT_SERVER_URL,
            )
        )
    container.add_item(row)

    view: LayoutView = LayoutView(timeout=None)
    view.add_item(container)
    return view


class WelcomeService:
    """Welcomes a server that joins the Global-Chat: the new server reads an introduction in its channel, and every
    connected server is told about the newcomer. A server that came back is announced again only if it was away for
    `WELCOME_AWAY_HOURS` and another server connected meanwhile (nobody can fill the chat with join and leave), a chat
    that was only moved is not announced at all."""

    def __init__(
        self,
        client: Client,
        registry: GuildRegistry,
        stats: StatsService,
        store: MessageStore,
        queue: DeliveryQueue,
    ) -> None:
        """Create it with the parts it needs to send a message to all servers."""
        self._client: Client = client
        self._registry: GuildRegistry = registry
        self._stats: StatsService = stats
        self._store: MessageStore = store
        self._queue: DeliveryQueue = queue

    async def introduce(self, channel: Messageable, language: SupportedLanguage) -> bool:
        """Show the introduction in the channel of the new server and pin it. Returns whether it could be sent (a pin that
        does not work - the channel has 50 pinned messages already - is no reason to say it failed)."""
        bot_user = self._client.user
        assert bot_user is not None
        view: LayoutView = intro_view(language, bot_invite_url(bot_user.id))
        try:
            message: Message = await channel.send(view=view, allowed_mentions=AllowedMentions.none())
        except Forbidden, HTTPException:
            logger.info("Could not send the Global-Chat introduction")
            return False

        try:
            await message.pin(reason="Global-Chat introduction")
        except Forbidden, HTTPException:
            logger.info("Could not pin the Global-Chat introduction")
        return True

    async def is_news(self, config: GuildConfig) -> bool:
        """Whether the server is worth an announcement: it is new - or it was away for `WELCOME_AWAY_HOURS` and at least one
        other server has connected since it left (so it is not the same server again and again)."""
        departure: Departure | None = await get_departure(config.guild_id, WELCOME_AWAY_HOURS)
        if departure is None:
            return True
        if not departure.long_ago:
            return False

        return any(
            other.guild_id != config.guild_id and other.joined_at > departure.left_at for other in self._registry.all()
        )

    async def announce(self, config: GuildConfig, name: str) -> bool:
        """Tell all connected servers that `config`'s server joined (queue priority 4). Returns `False` if the server is no
        news (see `is_news`)."""
        if not await self.is_news(config):
            return False

        message_id: int = new_message_id()
        self._store.add_message(
            MessageRecord(
                id=message_id,
                type=MessageType.SERVER_JOIN,
                author_id=None,
                origin_guild_id=config.guild_id,
                origin_channel_id=config.channel_id,
                origin_message_id=None,
                content=name,
                attachments=None,
                reply_to_id=None,
                status=MessageStatus.PENDING,
                created_at=utc_now(),
            )
        )

        stats: ServerStats | None = self._stats.get(config.guild_id)
        payloads: dict[SupportedLanguage, OutgoingMessage] = {}
        jobs: list[DeliveryJob] = []
        for target in self._registry.active():
            payload: OutgoingMessage = payloads.setdefault(
                target.language,
                welcome_message(target.language, shown_server(config, stats), name, shown_invite(config, stats)),
            )
            jobs.append(DeliveryJob(target.guild_id, message_id, DeliveryAction.SEND, QueuePriority.SERVER_JOIN, payload))

        batch = self._queue.enqueue_batch(message_id, jobs)
        run_in_background(self._finish(message_id, batch))
        return True

    async def _finish(self, message_id: int, batch: Batch) -> None:
        """Mark the announcement as done once every server has it."""
        await batch.wait()
        self._store.mark_distributed(message_id)
