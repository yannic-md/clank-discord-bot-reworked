import logging
from dataclasses import replace
from logging import Logger
from typing import Any

from discord import ButtonStyle, Embed, Interaction, Member, RadioGroupOption, SelectOption, Thread, User
from discord.abc import GuildChannel
from discord.ui import Button, Label, LayoutView, Modal, RadioGroup, Select, View
from discord.utils import MISSING

from core.db.repositories.global_chat.guild_repository import set_guild_custom_design
from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.custom_template import DESIGN_OF_KIND, CustomTemplate
from features.global_chat.common.registry import GuildConfig
from features.global_chat.designs.custom.check import DesignFinding, check_design
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.variables import STAND_INS
from features.global_chat.designs.registry import render_message
from features.global_chat.entrypoints.commands.design_choice.custom_design_tools import (
    custom_text,
    language_name,
    placeholder_tools,
    problem_text,
    template_of,
)
from features.global_chat.entrypoints.commands.design_choice.design import (
    CUSTOM_CHOICE,
    PREVIEW_TIMEOUT_SECONDS,
    sample_message,
    show_design,
)
from features.global_chat.rules.rules_editor import LANGUAGE_EMOJIS
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.templates import nodes_from_data
from features.misc.builder.container.views.base import send_overflow_notes
from features.misc.builder.container.views.base import track_active_view as track_container_view
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.templates import rebuild_embed
from features.misc.builder.embed.views import EmbedBuilderGUI
from features.misc.builder.embed.views.base import track_active_view as track_embed_view
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.library.ui.screen import dismiss
from features.misc.builder.session import HandOver

logger: Logger = logging.getLogger("discord")

BUILDERS: tuple[PayloadKind, ...] = (PayloadKind.CONTAINER, PayloadKind.EMBED)
DESIGN_OPTIONS: tuple[tuple[str, str], ...] = (  # the designs to choose from, each with its emoji
    (MessageDesign.CONTAINER.value, "📦"),
    (MessageDesign.CONTAINER_COMPACT.value, "🧩"),
    (MessageDesign.CLASSIC.value, "📰"),
    (MessageDesign.CLASSIC_COMPACT.value, "💼"),
    (MessageDesign.PLAIN.value, "💬"),
    (CUSTOM_CHOICE, "🎨"),
)


async def ask_design(interaction: Interaction) -> None:
    """Open the window that asks which design the messages of the chat are to have."""
    guild_id = interaction.guild_id
    assert guild_id is not None

    language: SupportedLanguage = await get_language(interaction)
    config: GuildConfig | None = get_runtime().registry.get(guild_id)
    if config is None:
        await interaction.response.send_message(translate(language, "global_chat.design.not_connected"), ephemeral=True)
        return

    await interaction.response.send_modal(DesignModal(language, config))


class DesignModal(Modal):
    """The window that asks for the design - and, for a design of the server's own, for which language it is and with
    which builder it is made."""

    def __init__(self, language: SupportedLanguage, config: GuildConfig) -> None:
        """It speaks `language` and starts with the design of the server, its language and the builder of its template."""
        super().__init__(
            title=translate(language, "global_chat.setup_menu.design_modal.title"), timeout=PREVIEW_TIMEOUT_SECONDS
        )
        self.language: SupportedLanguage = language
        chosen: str = CUSTOM_CHOICE if config.design in DESIGN_OF_KIND.values() else config.design.value
        self.design_input: Select = Select(
            options=[
                SelectOption(
                    label=translate(language, f"global_chat.setup_menu.design_modal.options.{value}"),
                    value=value,
                    description=translate(language, f"global_chat.setup_menu.design_modal.descriptions.{value}"),
                    emoji=emoji,
                    default=value == chosen,
                )
                for value, emoji in DESIGN_OPTIONS
            ]
        )
        self.language_input: Select = Select(
            options=[
                SelectOption(
                    label=language_name(language, member),
                    value=member.value,
                    emoji=LANGUAGE_EMOJIS[member],
                    default=member is config.language,
                )
                for member in SupportedLanguage
            ]
        )
        current: CustomTemplate | None = config.custom
        before: PayloadKind = PayloadKind.CONTAINER if current is None else current.kind
        self.how_input: RadioGroup = RadioGroup(
            options=[
                RadioGroupOption(
                    label=custom_text(language, f"modal.how.{kind.value}"),
                    value=kind.value,
                    description=custom_text(language, f"modal.how.{kind.value}_description"),
                    default=kind is before,
                )
                for kind in BUILDERS
            ]
        )
        self.add_item(
            Label(
                text=translate(language, "global_chat.setup_menu.design_modal.design.label"),
                component=self.design_input,
            )
        )
        for key, component in (("language", self.language_input), ("how", self.how_input)):
            self.add_item(
                Label(
                    text=custom_text(language, f"modal.{key}.label"),
                    description=translate(language, "global_chat.setup_menu.design_modal.only_custom"),
                    component=component,
                )
            )

    async def on_submit(self, interaction: Interaction) -> None:
        """Show the chosen design, or open the builder for a design of the server's own."""
        design: str = self.design_input.values[0]
        if design != CUSTOM_CHOICE:
            await show_design(interaction, design)
            return

        target = SupportedLanguage(self.language_input.values[0])
        kind = PayloadKind(self.how_input.value or PayloadKind.CONTAINER.value)
        await open_design_builder(interaction, self.language, target, kind)


async def open_design_builder(
    interaction: Interaction,
    language: SupportedLanguage,
    target: SupportedLanguage,
    kind: PayloadKind,
    template: CustomTemplate | None = None,
) -> None:
    """Open the container or the embed builder in a message of its own, set up to hand the design over (no buttons and no
    dropdowns, pictures may be placeholders). The builder speaks `language`, the design is for `target`: it starts with
    `template`, else with the template of the server for `target` if it was made with the same builder, else with an
    example in `target`."""
    channel = interaction.channel
    if not isinstance(interaction.user, Member) or not isinstance(channel, GuildChannel | Thread):
        await interaction.response.send_message(custom_text(language, "no_channel"), ephemeral=True)
        return

    if template is None:
        config: GuildConfig | None = get_runtime().registry.get(interaction.user.guild.id)
        current: CustomTemplate | None = None if config is None else config.customs.get(target)
        template = current if current is not None and current.kind is kind else example_template(kind, target)

    hand_over = HandOver(
        label=custom_text(language, "set"),
        back_label=custom_text(language, "back"),
        on_set=lambda taken, payload: take_design(taken, language, target, payload),
        on_back=dismiss,
        stand_ins=STAND_INS,
        placeholders=placeholder_tools(language, target),
    )
    common: dict[str, Any] = {
        "guild_id": interaction.user.guild.id,
        "slashcmd_author_id": interaction.user.id,
        "slashcmd_author": interaction.user,
        "slashcmd_channel": channel,
        "language": language,
        "hand_over": hand_over,
    }

    view: EmbedBuilderGUI | MainView
    arguments: dict[str, Any]
    if kind is PayloadKind.EMBED:
        embeds: list[Embed] = [rebuild_embed(entry) for entry in template.data]
        embed_view = EmbedBuilderGUI(BuilderSession(content=template.content, embeds=embeds, **common))
        track_embed_view(embed_view)
        arguments = {"content": embed_view.content, "embeds": embed_view.embeds, "view": embed_view}
        view = embed_view
    else:
        session = ContainerBuilderSession(**common)
        nodes, _ = nodes_from_data(session, template.data)
        if nodes:
            session.components = nodes
        container_view = MainView(session)
        track_container_view(container_view)
        arguments = {"view": container_view}
        view = container_view

    if interaction.response.is_done():
        view.message = await interaction.followup.send(**arguments, ephemeral=True, wait=True)
    else:
        await interaction.response.send_message(**arguments, ephemeral=True)
        view.message = await interaction.original_response()
    if isinstance(view, MainView):
        await send_overflow_notes(interaction, view)


def question_text(language: SupportedLanguage, config: GuildConfig, target: SupportedLanguage) -> str:
    """The question whether the design for `target` is to be used - for another language than that of the server, it also
    says what the server is sent meanwhile."""
    question: str = custom_text(language, "question", target=language_name(language, target))
    if target is config.language:
        return question

    key: str = "question_default" if config.custom is None else "question_kept"
    return f"{question}\n{custom_text(language, key, server=language_name(language, config.language))}"


async def take_design(
    interaction: Interaction, language: SupportedLanguage, target: SupportedLanguage, payload: MessagePayload
) -> str | None:
    """Check what the builder handed over. Returns what is wrong with it (the builder stays open); else the builder goes and
    the admin sees the design with a sample message and is asked whether to use it."""
    guild_id = interaction.guild_id
    assert guild_id is not None
    runtime: GlobalChatRuntime = get_runtime()
    config: GuildConfig | None = runtime.registry.get(guild_id)
    if config is None:
        return translate(language, "global_chat.design.not_connected")

    template: CustomTemplate = template_of(payload)
    finding: DesignFinding | None = check_design(template, target)
    if finding is not None:
        return problem_text(language, finding)

    await dismiss(interaction)
    guild = interaction.guild
    user: Member | User = (guild.get_member(interaction.user.id) if guild is not None else None) or interaction.user
    sample = await sample_message(runtime, replace(config, language=target), user)
    shown = render_message(template.design, sample, target, template)
    files = [file.to_discord() for file in shown.files]
    view: View | LayoutView | None = shown.view
    if isinstance(view, LayoutView):
        await interaction.followup.send(view=view, files=files, ephemeral=True)
    else:
        await interaction.followup.send(
            content=shown.content or MISSING, embeds=list(shown.embeds), files=files, ephemeral=True
        )

    question = CustomDesignQuestion(language, guild_id, target, template)
    await interaction.followup.send(content=question_text(language, config, target), view=question, ephemeral=True)
    return None


class CustomDesignQuestion(View):
    """Below the sample message: use the design, go on building it, or leave it."""

    def __init__(
        self, language: SupportedLanguage, guild_id: int, target: SupportedLanguage, template: CustomTemplate
    ) -> None:
        """Ask about `template`, for the server `guild_id` and the language `target`."""
        super().__init__(timeout=PREVIEW_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.guild_id: int = guild_id
        self.target: SupportedLanguage = target
        self.template: CustomTemplate = template

        for label, style, emoji, callback in (
            (custom_text(language, "apply"), ButtonStyle.success, "✅", self._apply),
            (custom_text(language, "edit"), ButtonStyle.secondary, "✏️", self._edit),
            (translate(language, "global_chat.design.cancel"), ButtonStyle.danger, "✖️", self._cancel),
        ):
            button: Button[Any] = Button(label=label, style=style, emoji=emoji)
            button.callback = callback  # type: ignore[method-assign]
            self.add_item(button)

    async def _apply(self, interaction: Interaction) -> None:
        """Use the design for every message the server is sent in this language from now on."""
        if get_runtime().registry.get(self.guild_id) is None:
            await self._close(interaction, translate(self.language, "global_chat.design.not_connected"))
            return

        # noinspection PyBroadException
        try:
            await set_guild_custom_design(self.guild_id, self.template.design, self.target, self.template.to_data())
        except Exception:
            logger.exception("Could not store the design of server %s", self.guild_id)
            await interaction.response.send_message(translate(self.language, "global_chat.design.failed"), ephemeral=True)
            return

        get_runtime().registry.set_custom_design(self.guild_id, self.target, self.template)
        name: str = translate(self.language, f"global_chat.design.names.{self.template.design.value}")
        await self._close(interaction, translate(self.language, "global_chat.design.saved", name=name))

    async def _edit(self, interaction: Interaction) -> None:
        """Go back to the builder with what was built."""
        await self._close(interaction, custom_text(self.language, "editing"))
        await open_design_builder(interaction, self.language, self.target, self.template.kind, self.template)

    async def _cancel(self, interaction: Interaction) -> None:
        """Leave the design of the server as it is."""
        await self._close(interaction, translate(self.language, "global_chat.design.cancelled"))

    async def _close(self, interaction: Interaction, shown: str) -> None:
        """Show `shown` in place of the question: nothing is left to click."""
        self.stop()
        await interaction.response.edit_message(content=shown, view=None)
