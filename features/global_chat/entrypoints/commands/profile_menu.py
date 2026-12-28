from typing import Any

from discord import (
    Attachment,
    ButtonStyle,
    Client,
    Colour,
    HTTPException,
    Interaction,
    SeparatorSpacing,
    TextStyle,
    Webhook,
)
from discord.ui import (
    ActionRow,
    Button,
    Container,
    FileUpload,
    Label,
    LayoutView,
    Modal,
    Section,
    Separator,
    TextDisplay,
    TextInput,
    Thumbnail,
)

from core.db.repositories.global_chat.guild_repository import get_guild_webhook_avatar
from core.discord_api.limits import MAX_WEBHOOK_USERNAME
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import code_span
from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.server_profile import (
    DescriptionProblem,
    invite_visible,
    shown_description,
)
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import MENU_TIMEOUT_SECONDS, MESSAGE_EMBED_COLOUR, SERVER_DESCRIPTION_MAX_LENGTH
from features.global_chat.entrypoints.commands.navigation import back_button, notice_box, screen_button
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.global_chat.setup import profile_service
from features.global_chat.setup.chat_webhook import WEBHOOK_NAME, complete_identity
from features.global_chat.setup.webhook_identity import IdentityProblem, WebhookIdentity, name_problem, read_avatar
from features.misc.builder.interactive.editor.screens.controls import Callback


def _text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    return translate(language, f"global_chat.profile_menu.{key}", **variables)


async def webhook_avatar_url(client: Client, config: GuildConfig) -> str | None:
    """The picture the webhook of a server's chat has now, `None` if it cannot be looked up. A webhook without any
    picture gets the one it is meant to have first: that of the server, else that of the bot."""
    webhook: Webhook = Webhook.partial(config.webhook_id, config.webhook_token, client=client)
    try:
        found: Webhook = await webhook.fetch(prefer_auth=False)
    except HTTPException:
        return None
    bot_user = client.user
    if found.avatar is None and bot_user is not None:
        identity = WebhookIdentity(config.webhook_name, await get_guild_webhook_avatar(config.guild_id))
        found = await complete_identity(found, identity, bot_user)
    return found.display_avatar.url


async def open_profile(interaction: Interaction, language: SupportedLanguage, *, on_back: Callback | None) -> None:
    """Show the profile of the server of `interaction` (which is connected). `on_back` adds the button that leads back to
    where it was opened from; without it the profile is a message of its own."""
    assert interaction.guild_id is not None
    guild_id: int = interaction.guild_id
    if on_back is None:
        await interaction.response.defer(ephemeral=True, thinking=True)
    else:
        await interaction.response.defer()

    config: GuildConfig | None = get_runtime().registry.get(guild_id)
    avatar_url: str | None = None
    if config is not None:
        await get_runtime().stats.load_description(guild_id)  # (it may have been changed in Discord just now)
        avatar_url = await webhook_avatar_url(get_runtime().client, config)
    view: LayoutView = profile_screen(language, guild_id, avatar_url=avatar_url, on_back=on_back)
    if on_back is None:
        await interaction.followup.send(view=view, ephemeral=True)
    else:
        await interaction.edit_original_response(view=view)


def profile_screen(
    language: SupportedLanguage,
    guild_id: int,
    *,
    avatar_url: str | None,
    on_back: Callback | None,
    notice: str | None = None,
    done: bool = False,
) -> LayoutView:
    """The profile of a server as it is now - or, if it is not connected any more, only that."""
    config: GuildConfig | None = get_runtime().registry.get(guild_id)
    if config is None:
        view: LayoutView = LayoutView(timeout=None)
        view.add_item(notice_box(translate(language, "global_chat.setup.not_connected"), done=False))
        return view
    return ProfileView(language, config, avatar_url=avatar_url, on_back=on_back, notice=notice, done=done)


class ProfileView(LayoutView):
    """The profile of a connected server and the buttons that change it."""

    def __init__(
        self,
        language: SupportedLanguage,
        config: GuildConfig,
        *,
        avatar_url: str | None,
        on_back: Callback | None,
        notice: str | None = None,
        done: bool = False,
    ) -> None:
        """Show the profile of `config`; `avatar_url` is the picture of its webhook (`None`: it is left out). `notice` says
        what just happened and `done` whether it was carried out (its box is green then, else orange)."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.guild_id: int = config.guild_id
        self.avatar_url: str | None = avatar_url
        self.on_back: Callback | None = on_back
        stats: ServerStats | None = get_runtime().stats.get(config.guild_id)
        self.invite_shown: bool = invite_visible(config, stats)

        container: Container = Container(accent_colour=Colour(MESSAGE_EMBED_COLOUR))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_identity(container, config)
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_description(container, config, stats)
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_invite(container)
        self.add_item(container)
        if notice:
            self.add_item(notice_box(notice, done=done))
        if on_back is not None:
            self.add_item(ActionRow(back_button(language, on_back)))

    def _add_description(self, container: Container, config: GuildConfig, stats: ServerStats | None) -> None:
        """What stands below the name of the server, where it comes from, and the buttons to change or take it back."""
        lines: list[str] = [_text(self.language, "description.title")]
        shown: str | None = shown_description(config, stats)  # (as the others see it: shortened if it is long)
        if shown is None:
            lines.append(_text(self.language, "description.none"))
        else:
            lines.append(_text(self.language, "description.shown", text=code_span(shown)))
            lines.append(_text(self.language, "description.discord" if config.description is None else "description.own"))
        container.add_item(TextDisplay("\n".join(lines)))
        change: Button[Any] = screen_button(
            _text(self.language, "change"), self._ask_description, emoji="✏️", style=ButtonStyle.blurple
        )
        delete: Button[Any] = screen_button(
            _text(self.language, "description.delete"),
            self._delete_description,
            emoji="🗑️",
            style=ButtonStyle.danger,
            disabled=shown is None and not config.description,  # (there is nothing to delete)
        )
        container.add_item(ActionRow(change, delete))

    def _add_identity(self, container: Container, config: GuildConfig) -> None:
        """How the webhook of the chat is called and looks, and the buttons to change or reset it."""
        lines: list[str] = [
            _text(self.language, "identity.title"),
            _text(self.language, "identity.name", name=code_span(config.webhook_name or WEBHOOK_NAME)),
            _text(self.language, "identity.local"),
        ]
        text: TextDisplay = TextDisplay("\n".join(lines))
        if self.avatar_url:
            container.add_item(Section(text, accessory=Thumbnail(self.avatar_url)))
        else:
            container.add_item(text)
        change: Button[Any] = screen_button(
            _text(self.language, "change"), self._ask_identity, emoji="✏️", style=ButtonStyle.blurple
        )
        reset: Button[Any] = screen_button(_text(self.language, "reset"), self._reset_identity, emoji="↩️")
        container.add_item(ActionRow(change, reset))

    def _add_invite(self, container: Container) -> None:
        """Whether the other servers get the invite, with the switch beside it."""
        lines: list[str] = [
            _text(self.language, "invite.title"),
            f"-# {_text(self.language, 'invite.shown' if self.invite_shown else 'invite.hidden')}",
        ]
        switch: Button[Any] = Button(
            label=_text(self.language, "invite.on" if self.invite_shown else "invite.off"),
            style=ButtonStyle.success if self.invite_shown else ButtonStyle.danger,
        )
        switch.callback = self._switch_invite  # type: ignore[method-assign]
        container.add_item(Section(TextDisplay("\n".join(lines)), accessory=switch))

    async def redraw(self, interaction: Interaction, *, notice: str | None = None, done: bool = False) -> None:
        """Replace the screen of an answered interaction by the profile as it is now."""
        self.stop()
        view: LayoutView = profile_screen(
            self.language,
            self.guild_id,
            avatar_url=self.avatar_url,
            on_back=self.on_back,
            notice=notice,
            done=done,
        )
        await interaction.edit_original_response(view=view)

    async def _ask_description(self, interaction: Interaction) -> None:
        """Open the window for the description."""
        config: GuildConfig | None = get_runtime().registry.get(self.guild_id)
        await interaction.response.send_modal(DescriptionModal(self, None if config is None else config.description))

    async def _delete_description(self, interaction: Interaction) -> None:
        """Delete the description of the server: nothing stands below its name then, also not what Discord says."""
        await interaction.response.defer()
        await profile_service.write_description(get_runtime(), self.guild_id, "", interaction.user.id)
        await self.redraw(interaction, notice=_text(self.language, "description.removed"), done=True)

    async def _ask_identity(self, interaction: Interaction) -> None:
        """Open the window for the name and picture of the webhook."""
        config: GuildConfig | None = get_runtime().registry.get(self.guild_id)
        await interaction.response.send_modal(IdentityModal(self, None if config is None else config.webhook_name))

    async def _reset_identity(self, interaction: Interaction) -> None:
        """Give the webhook the name and picture of the bot again."""
        await interaction.response.defer()
        await self.use_identity(interaction, WebhookIdentity(), "identity.removed")

    async def use_identity(self, interaction: Interaction, identity: WebhookIdentity, done_key: str) -> None:
        """Give the webhook `identity` and show the profile again; `done_key` is the text that says it worked."""
        runtime: GlobalChatRuntime = get_runtime()
        config: GuildConfig | None = runtime.registry.get(self.guild_id)
        if config is None:
            await self.redraw(interaction)  # (it says so)
            return

        problem: IdentityProblem | None = await profile_service.change_identity(runtime, config, identity)
        if problem is None:
            self.avatar_url = await webhook_avatar_url(runtime.client, config)
        notice: str = _text(self.language, done_key if problem is None else f"identity.problems.{problem.value}")
        await self.redraw(interaction, notice=notice, done=problem is None)

    async def _switch_invite(self, interaction: Interaction) -> None:
        """Show the invite to the other servers, or stop showing it."""
        await interaction.response.defer()
        await profile_service.choose_invite(get_runtime(), self.guild_id, not self.invite_shown)
        await self.redraw(interaction)


class DescriptionModal(Modal):
    """The window the server says what it is about in."""

    def __init__(self, profile: ProfileView, current: str | None) -> None:
        """It starts with what the server says now; `profile` is shown again afterwards."""
        super().__init__(title=_text(profile.language, "description.modal.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.profile: ProfileView = profile
        self.text_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=SERVER_DESCRIPTION_MAX_LENGTH,
            default=current or None,
            placeholder=_text(profile.language, "description.modal.placeholder"),
        )
        self.add_item(
            Label(
                text=_text(profile.language, "description.modal.label"),
                description=_text(profile.language, "description.modal.description"),
                component=self.text_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Take the text, or say why not."""
        await interaction.response.defer()
        language: SupportedLanguage = self.profile.language
        written: str = self.text_input.value.strip()
        config: GuildConfig | None = get_runtime().registry.get(self.profile.guild_id)
        if not written and config is not None and config.description is None:
            await self.profile.redraw(interaction)  # (nothing typed where nothing was typed: what Discord says stays)
            return
        problem: DescriptionProblem | None = await profile_service.write_description(
            get_runtime(), self.profile.guild_id, written, interaction.user.id
        )
        if problem is not None:
            key: str = f"description.problems.{problem.value}"
            await self.profile.redraw(interaction, notice=_text(language, key, limit=SERVER_DESCRIPTION_MAX_LENGTH))
            return
        notice: str = _text(language, "description.saved" if written else "description.removed")
        await self.profile.redraw(interaction, notice=notice, done=True)


class IdentityModal(Modal):
    """The window that names the webhook of the chat and gives it a picture."""

    def __init__(self, profile: ProfileView, current: str | None) -> None:
        """It starts with the name the server gave it; `profile` is shown again afterwards."""
        super().__init__(title=_text(profile.language, "identity.modal.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.profile: ProfileView = profile
        language: SupportedLanguage = profile.language
        self.name_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=MAX_WEBHOOK_USERNAME,
            default=current,
            placeholder=WEBHOOK_NAME,
        )
        self.picture_input: FileUpload = FileUpload(required=False, min_values=0, max_values=1)
        for key, component in (("name", self.name_input), ("picture", self.picture_input)):
            self.add_item(
                Label(
                    text=_text(language, f"identity.modal.{key}.label"),
                    description=_text(language, "identity.modal.picture.description") if key == "picture" else None,
                    component=component,
                )
            )

    async def on_submit(self, interaction: Interaction) -> None:
        """Take name and picture, or say why not."""
        await interaction.response.defer()
        language: SupportedLanguage = self.profile.language
        name: str = " ".join(self.name_input.value.split())
        uploads: list[Attachment] = self.picture_input.values

        problem: IdentityProblem | None = name_problem(name) if name else None
        avatar: bytes | None = None
        if problem is None and uploads:
            read: bytes | IdentityProblem = await read_avatar(uploads[0])
            if isinstance(read, IdentityProblem):
                problem = read
            else:
                avatar = read
        if problem is not None:
            key: str = f"identity.problems.{problem.value}"
            await self.profile.redraw(interaction, notice=_text(language, key, limit=MAX_WEBHOOK_USERNAME))
            return

        if avatar is None:  # without a new picture the one the server chose stays
            avatar = await get_guild_webhook_avatar(self.profile.guild_id)
        chosen: str | None = None if name in ("", WEBHOOK_NAME) else name
        await self.profile.use_identity(interaction, WebhookIdentity(chosen, avatar), "identity.saved")
