import logging
import re
from dataclasses import replace
from logging import Logger
from typing import Any

from discord import ButtonStyle, Interaction, Member, User
from discord.ui import ActionRow, Button, LayoutView, TextDisplay, View

from core.db.repositories.global_chat.guild_repository import set_guild_design
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.ids import new_message_id
from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.server_profile import shown_invite, shown_server
from features.global_chat.config import AUTHOR_AVATAR_PIXELS
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.plain import plain_text
from features.global_chat.designs.registry import COMPONENT_DESIGNS, render_message
from features.global_chat.designs.shared import BLANK_LINE
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, LinkCard, ReplyPreview, bot_identity
from features.global_chat.previews.status_avatar import AuthorPicture
from features.global_chat.runtime import GlobalChatRuntime, get_runtime

logger: Logger = logging.getLogger("discord")

PREVIEW_TIMEOUT_SECONDS: int = 900
"""How long the buttons below a preview of a design keep working (as long as in the builders)."""
SAMPLE_LINK: str = "https://discord.com"
CUSTOM_CHOICE: str = "custom"
"""The value of the choice for a design of the server's own (the others are the values of `MessageDesign`)."""
_MASKED_LINK = re.compile(r"\[([^\[\]]*)]\(<[^<>]*>\)")


def design_name(language: SupportedLanguage, design: MessageDesign) -> str:
    """What a design is called."""
    return translate(language, f"global_chat.design.names.{design.value}")


def already_used(language: SupportedLanguage, design: MessageDesign) -> str:
    """The error for choosing the design a server has already."""
    return translate(language, "global_chat.design.already_used", name=design_name(language, design))


async def sample_message(runtime: GlobalChatRuntime, config: GuildConfig, user: Member | User) -> ChatMessage:
    """A message of `user` as it would arrive from this server, in the language of the server: with a quote and a shared
    link, so that all parts of a design can be seen."""
    picture: AuthorPicture | None = await runtime.avatars.picture_of(user)
    author: ChatAuthor = ChatAuthor(
        user.id,
        user.global_name or user.name,
        user.display_avatar.replace(size=AUTHOR_AVATAR_PIXELS, static_format="png").url,
        user.name,
        level=runtime.experience.level_of(user.id),
    )
    return ChatMessage(
        message_id=new_message_id(),
        author=runtime.preferences.as_shown(author),
        content=translate(config.language, "global_chat.design.sample.text"),
        origin=shown_server(config, runtime.stats.get(config.guild_id)),
        invite_url=shown_invite(config, runtime.stats.get(config.guild_id)),
        reply=ReplyPreview(
            translate(config.language, "global_chat.design.sample.reply_name"),
            translate(config.language, "global_chat.design.sample.reply_text"),
        ),
        cards=(LinkCard(SAMPLE_LINK, translate(config.language, "global_chat.design.sample.link_title")),),
        avatar_file=None if picture is None else picture.beside,
        avatar_icon_file=None if picture is None else picture.icon,
        bot=bot_identity(runtime.client.user),
    )


def _as_shown(content: str) -> str:
    """The text of a plain message as it reads in the chat, for a code block: without its formatting and without the
    addresses behind its links (nothing of that is drawn there)."""
    return _MASKED_LINK.sub(r"\1", content).removeprefix("-# ").replace("`", "").replace(BLANK_LINE, "")


class DesignPreview:
    """The answer of the command: the question whether a design is to be used, below it the sample message in that design,
    and the buttons for yes and no."""

    def __init__(
        self,
        language: SupportedLanguage,
        config: GuildConfig,
        design: MessageDesign,
        chat: ChatMessage,
    ) -> None:
        """Make the preview of `design` for the server of `config`; `language` is the one of the admin."""
        self._language: SupportedLanguage = language
        self._guild_id: int = config.guild_id
        self._design: MessageDesign = design
        name: str = design_name(language, design)
        question: str = translate(language, "global_chat.design.question", name=name.upper())
        if design is MessageDesign.PLAIN:  # it answers with no quote in its text: the sample is a message of its own
            chat = replace(chat, reply=None)

        self.confirm: Button[Any] = Button(
            style=ButtonStyle.success, emoji="✅", label=translate(language, "global_chat.design.apply", name=name)
        )
        self.confirm.callback = self._apply  # type: ignore[method-assign]
        self.cancel: Button[Any] = Button(
            style=ButtonStyle.danger, emoji="✖️", label=translate(language, "global_chat.design.cancel")
        )
        self.cancel.callback = self._cancel  # type: ignore[method-assign]

        self.content: str = ""
        """The question above a preview of embeds (a container has it inside its view)."""
        self.message: OutgoingMessage
        self.view: View | LayoutView
        if design in COMPONENT_DESIGNS:
            self.message = COMPONENT_DESIGNS[design](chat, config.language, heading=question)
            view = self.message.view
            assert isinstance(view, LayoutView)
            view.timeout = PREVIEW_TIMEOUT_SECONDS
            view.add_item(ActionRow(self.confirm, self.cancel))
        else:
            self.message = render_message(design, chat, config.language)
            view = View(timeout=PREVIEW_TIMEOUT_SECONDS)
            view.add_item(self.confirm)
            view.add_item(self.cancel)
            self.content = question
            if design is MessageDesign.PLAIN:
                # an answer to a command cannot take another name and picture, and Discord would draw large cards for the
                # links of the message: the name and the text stand in a code block, as they read in the chat
                note: str = translate(language, "global_chat.design.plain_note")
                shown: str = _as_shown(plain_text(chat, config.language))
                sample: str = "\n".join(("```", self.message.username or "", shown, "```"))
                self.content = "\n\n".join((question, note, sample))
        self.view = view

    async def _apply(self, interaction: Interaction) -> None:
        """Use the design for every message the server is sent from now on."""
        config: GuildConfig | None = get_runtime().registry.get(self._guild_id)
        if config is not None and config.design is self._design:  # (chosen since the question was asked)
            await self._close(interaction, already_used(self._language, self._design))
            return

        # noinspection PyBroadException
        try:
            await set_guild_design(self._guild_id, self._design)
        except Exception:
            logger.exception("Could not store the design of server %s", self._guild_id)
            await interaction.response.send_message(translate(self._language, "global_chat.design.failed"), ephemeral=True)
            return

        get_runtime().registry.set_design(self._guild_id, self._design)
        saved: str = translate(self._language, "global_chat.design.saved", name=design_name(self._language, self._design))
        await self._close(interaction, saved)

    async def _cancel(self, interaction: Interaction) -> None:
        """Leave the design of the server as it is."""
        await self._close(interaction, translate(self._language, "global_chat.design.cancelled"))

    async def _close(self, interaction: Interaction, text: str) -> None:
        """Show `text` in place of the question and its preview: nothing is left to click."""
        self.view.stop()
        if isinstance(self.view, LayoutView):  # (a message of components cannot become one of plain text)
            notice: LayoutView = LayoutView(timeout=None)
            notice.add_item(TextDisplay(text))
            await interaction.response.edit_message(view=notice, attachments=[])
            return
        await interaction.response.edit_message(content=text, embeds=[], attachments=[], view=None)

    async def answer(self, interaction: Interaction) -> None:
        """Answer the command (deferred already) with the preview."""
        files = [file.to_discord() for file in self.message.files]
        view: View | LayoutView = self.view
        if isinstance(view, LayoutView):
            await interaction.followup.send(view=view, files=files, ephemeral=True)
            return
        await interaction.followup.send(
            content=self.content, embeds=list(self.message.embeds), view=view, files=files, ephemeral=True
        )


async def show_design(interaction: Interaction, design: str) -> None:
    """Ask the admin whether `design` (a value of `MessageDesign`) is to be used, with a preview of it."""
    guild_id = interaction.guild_id
    assert guild_id is not None

    language: SupportedLanguage = await get_language(interaction)
    runtime: GlobalChatRuntime = get_runtime()
    config: GuildConfig | None = runtime.registry.get(guild_id)
    if config is None:
        await interaction.response.send_message(translate(language, "global_chat.design.not_connected"), ephemeral=True)
        return

    chosen: MessageDesign = MessageDesign(design)
    if chosen is config.design:
        await interaction.response.send_message(already_used(language, chosen), ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)  # (also from a window: a message of its own)
    guild = interaction.guild
    user: Member | User = (guild.get_member(interaction.user.id) if guild is not None else None) or interaction.user
    chat: ChatMessage = await sample_message(runtime, config, user)
    await DesignPreview(language, config, chosen, chat).answer(interaction)
