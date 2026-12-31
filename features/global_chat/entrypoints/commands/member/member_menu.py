from enum import StrEnum
from typing import Any

from discord import Colour, Interaction, Member, SeparatorSpacing
from discord.ui import ActionRow, Container, LayoutView, Separator, TextDisplay, View

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.team import is_global_team
from features.global_chat.config import MENU_ACCENT_COLOUR, MENU_TIMEOUT_SECONDS
from features.global_chat.delivery.queue_status import OwnMessage, queue_view
from features.global_chat.entrypoints.commands.levels.level_menu import open_level
from features.global_chat.entrypoints.commands.levels.ranks_menu import open_ranks
from features.global_chat.entrypoints.commands.member.user_settings import SettingsView
from features.global_chat.entrypoints.commands.navigation import back_button, replace_screen, screen_button
from features.global_chat.entrypoints.commands.sent_messages.message_finder import own_options
from features.global_chat.entrypoints.commands.sent_messages.my_messages import MessagesView
from features.global_chat.rules.rules_editor import rules_reply
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.interactive.editor.screens.controls import Callback


class MenuPage(StrEnum):
    """The pages of `/global-chat` - also the values of its action."""

    SETTINGS = "settings"
    QUEUE = "queue"
    RULES = "rules"
    MESSAGES = "messages"
    LEVEL = "level"
    RANKS = "ranks"


PAGE_EMOJIS: dict[MenuPage, str] = {
    MenuPage.SETTINGS: "🔧",
    MenuPage.QUEUE: "📬",
    MenuPage.RULES: "📛",
    MenuPage.MESSAGES: "📝",
    MenuPage.LEVEL: "🏅",
    MenuPage.RANKS: "🏆",
}

# The buttons of the overview, row by row: the chat first, what is one's own below it.
OVERVIEW_ROWS: tuple[tuple[MenuPage, ...], ...] = (
    (MenuPage.SETTINGS, MenuPage.QUEUE, MenuPage.RULES),
    (MenuPage.MESSAGES, MenuPage.LEVEL, MenuPage.RANKS),
)


def _text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    return translate(language, f"global_chat.menu.{key}", **variables)


async def show_menu(interaction: Interaction, page: MenuPage | None = None) -> None:
    """Answer the command with the overview, or with the page the user asked for (which has no way back: they did not
    come from the overview)."""
    language: SupportedLanguage = await get_language(interaction)
    if await _open_drawn(interaction, language, page, on_back=None):
        return
    reply: dict[str, Any] = await page_reply(interaction, language, page, from_overview=False)
    await interaction.response.send_message(**reply, ephemeral=True)


async def _open_drawn(
    interaction: Interaction, language: SupportedLanguage, page: MenuPage | None, *, on_back: Callback | None
) -> bool:
    """Open a page that takes a moment and brings a picture (it answers the interaction itself); `False` for any other."""
    if page is MenuPage.LEVEL:
        await open_level(interaction, language, on_back=on_back)
    elif page is MenuPage.RANKS:
        await open_ranks(interaction, language, on_back=on_back)
    else:
        return False
    return True


def _opener(language: SupportedLanguage, page: MenuPage | None, *, fresh: bool = False) -> Callback:
    """What a button that leads to `page` (the overview if `None`) does."""

    async def press(interaction: Interaction) -> None:
        if await _open_drawn(interaction, language, page, on_back=_opener(language, None)):
            return
        reply: dict[str, Any] = await page_reply(interaction, language, page, from_overview=True)
        if page is None and not fresh:
            reply["attachments"] = []  # (the picture of the level page goes when the overview takes its place)
        await replace_screen(interaction, reply, fresh=fresh)

    return press


async def page_reply(
    interaction: Interaction,
    language: SupportedLanguage,
    page: MenuPage | None,
    *,
    from_overview: bool,
) -> dict[str, Any]:
    """The arguments of the message that shows `page` to the user of `interaction`. A page that was opened from the
    overview (`from_overview`) has a button that leads back there."""
    on_back: Callback | None = _opener(language, None) if from_overview else None
    match page:
        case MenuPage.SETTINGS:
            runtime: GlobalChatRuntime = get_runtime()
            level: int = runtime.experience.level_of(interaction.user.id)
            view = SettingsView(language, interaction.user, runtime.preferences, level=level, on_back=on_back)
            return {"view": view}
        case MenuPage.QUEUE:
            return {"view": await _queue_page(language, interaction.user.id, on_back)}
        case MenuPage.RULES:
            return _rules_page(interaction, language, from_overview=from_overview)
        case MenuPage.MESSAGES:
            return {"view": MessagesView(language, await own_options(interaction), on_back)}
        case _:
            assert interaction.guild_id is not None
            return {"view": OverviewView(language, interaction.guild_id)}


async def _queue_page(language: SupportedLanguage, user_id: int, on_back: Callback | None) -> LayoutView:
    """How busy the chat is and where the messages of the user are in the line."""
    runtime: GlobalChatRuntime = get_runtime()

    own: list[OwnMessage] = []
    for message_id in sorted(runtime.pipeline.pending_by_author.get(user_id, ())):
        progress: tuple[int, int] | None = runtime.queue.progress_of(message_id)
        position: int | None = runtime.queue.position_of(message_id)
        record: MessageRecord | None = await runtime.store.message(message_id)
        if progress is not None and position is not None and record is not None:
            remaining, total = progress
            own.append(OwnMessage(record.content, position, total - remaining, total))

    view: LayoutView = queue_view(
        language,
        runtime.queue.snapshot(),
        own,
        messages=runtime.queue.pending_messages,
        servers=len(runtime.registry.active()),
    )
    if on_back is not None:
        view.timeout = MENU_TIMEOUT_SECONDS
        view.add_item(ActionRow(back_button(language, on_back)))
    return view


def _rules_page(interaction: Interaction, language: SupportedLanguage, *, from_overview: bool) -> dict[str, Any]:
    """The rules - opened from the overview with a button that leads back, whatever they are made of."""
    editable: bool = isinstance(interaction.user, Member) and is_global_team(interaction.user)
    reply: dict[str, Any] = rules_reply(get_runtime().rules, language, editable=editable)
    if not from_overview:
        return reply
    back = back_button(language, _opener(language, None, fresh="embeds" in reply))

    view: LayoutView | View | None = reply.get("view")
    if isinstance(view, LayoutView):
        view.timeout = MENU_TIMEOUT_SECONDS
        view.add_item(ActionRow(back))
        return reply

    if view is None:  # rules of embeds, without the button of the team
        reply["view"] = View(timeout=MENU_TIMEOUT_SECONDS)
    classic: View = reply["view"]  # (the view of a message of embeds)
    classic.add_item(back)
    return reply


class OverviewView(LayoutView):
    """What `/global-chat` shows without an action: what the chat is and the buttons to its pages."""

    def __init__(self, language: SupportedLanguage, guild_id: int) -> None:
        """Say how the chat of the server `guild_id` is doing."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        runtime: GlobalChatRuntime = get_runtime()

        container: Container = Container(accent_colour=Colour(MENU_ACCENT_COLOUR))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(TextDisplay(_text(language, "intro")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        status: str = _status(language, runtime.registry.get(guild_id), len(runtime.registry.active()))
        container.add_item(TextDisplay(status))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        for row in OVERVIEW_ROWS:
            buttons = [
                screen_button(_text(language, f"pages.{page.value}"), _opener(language, page), emoji=PAGE_EMOJIS[page])
                for page in row
            ]
            container.add_item(ActionRow(*buttons))
        self.add_item(container)


def _status(language: SupportedLanguage, config: GuildConfig | None, servers: int) -> str:
    """How the chat of a server is doing, in a few words."""
    if config is None:
        return _text(language, "status.not_connected")
    if config.status is GuildStatus.BROKEN:
        return _text(language, "status.broken")

    key: str = "closed" if config.status is GuildStatus.CLOSED else "connected"
    return _text(language, f"status.{key}", channel=f"<#{config.channel_id}>", servers=servers)
