from typing import Any

from discord import ButtonStyle, Embed, Interaction, Member, SelectOption, Thread
from discord import RadioGroupOption as RadioOption
from discord.abc import GuildChannel
from discord.ui import ActionRow, Button, Label, LayoutView, Modal, RadioGroup, Select, View

from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.team import is_global_team
from features.global_chat.config import (
    RULES_EDITOR_TIMEOUT_SECONDS,
    RULES_EMBED_MAX_COUNT,
    RULES_TEMPLATE_MAX_COMPONENTS,
    RULES_TEMPLATE_MAX_TEXT,
)
from features.global_chat.rules.rules import RulesBook, RulesProblem, check_rules, rebuilt_embeds
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.templates import nodes_from_data
from features.misc.builder.container.views.base import send_overflow_notes
from features.misc.builder.container.views.base import track_active_view as track_container_view
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import EmbedBuilderGUI
from features.misc.builder.embed.views.base import track_active_view as track_embed_view
from features.misc.builder.interactive.editor.screens.controls import button
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.library.ui.screen import dismiss
from features.misc.builder.session import HandOver

BUILT_IN: str = "built_in"
"""The value of the choice that brings the built-in text back (the others are the values of `RulesKind`)."""
LANGUAGE_EMOJIS: dict[SupportedLanguage, str] = {SupportedLanguage.GERMAN: "🇩🇪", SupportedLanguage.ENGLISH: "🇺🇸"}
KIND_EMOJIS: dict[RulesKind, str] = {RulesKind.CONTAINER: "📦", RulesKind.EMBED: "🗂️"}
PROBLEM_LIMITS: dict[RulesProblem, int] = {
    RulesProblem.TOO_LONG: RULES_TEMPLATE_MAX_TEXT,
    RulesProblem.TOO_MANY: RULES_TEMPLATE_MAX_COMPONENTS,
    RulesProblem.TOO_MANY_EMBEDS: RULES_EMBED_MAX_COUNT,
}


def text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    """A text of the rules editor, in the language the editor speaks."""
    return translate(language, f"global_chat.rules.edit.{key}", **variables)


def may_edit(interaction: Interaction) -> bool:
    """Whether the user may change the rules *now* - asked for every click, not once when the buttons were shown."""
    return isinstance(interaction.user, Member) and is_global_team(interaction.user)


async def only_the_team(interaction: Interaction, language: SupportedLanguage) -> bool:
    """`may_edit` - and if not, the user is told so."""
    if may_edit(interaction):
        return True

    await interaction.response.send_message(text(language, "no_permission"), ephemeral=True)
    return False


class RulesMessageView(LayoutView):
    """The rules - and, for the Global-Team, a button that opens the window to change them."""

    def __init__(
        self,
        book: RulesBook,
        language: SupportedLanguage,
        *,
        editable: bool = False,
        rules_language: SupportedLanguage | None = None,
    ) -> None:
        """`editable` adds the button of the team; `rules_language` is the language of the rules that are shown (the one
        the view speaks, if it is not given). Nothing but the rules is in the message - no text of its own."""
        super().__init__(timeout=RULES_EDITOR_TIMEOUT_SECONDS if editable else None)
        self.language: SupportedLanguage = language
        self.editable: bool = editable

        for item in book.items(rules_language or language):
            self.add_item(item)

        if editable:
            edit: Control = button(
                "rules_edit", self._on_edit, label=text(language, "button"), style=ButtonStyle.secondary, emoji="✏️"
            )
            self.add_item(ActionRow(edit.item))

    async def interaction_check(self, interaction: Interaction) -> bool:
        """Only the Global-Team may press the button that edits. Rules without it have none to guard - a button that was
        put below them (the way back to the menu) is for everybody."""
        return not self.editable or await only_the_team(interaction, self.language)

    async def _on_edit(self, interaction: Interaction) -> None:
        """Open the window that asks how the rules are to be changed."""
        await interaction.response.send_modal(RulesModal(self.language))


class RulesEmbedView(View):
    """The button of the Global-Team under rules that are a message of embeds (the rules command and the editor answer
    with the message that suits the rules: see `rules_reply`)."""

    def __init__(self, language: SupportedLanguage) -> None:
        """The button speaks `language`."""
        super().__init__(timeout=RULES_EDITOR_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        edit: Button = Button(label=text(language, "button"), style=ButtonStyle.secondary, emoji="✏️")
        edit.callback = self._on_edit  # type: ignore[method-assign]
        self.add_item(edit)

    async def interaction_check(self, interaction: Interaction) -> bool:
        """Only the Global-Team may press the button."""
        return await only_the_team(interaction, self.language)

    async def _on_edit(self, interaction: Interaction) -> None:
        """Open the window that asks how the rules are to be changed."""
        await interaction.response.send_modal(RulesModal(self.language))


def rules_reply(
    book: RulesBook, language: SupportedLanguage, *, editable: bool = False, rules_language: SupportedLanguage | None = None
) -> dict[str, Any]:
    """The arguments of the message that shows the rules of `rules_language` (`language` if it is not given), for
    `send_message` and `followup.send`: the rules of the embed builder as a message of embeds, any others as Components V2.
    A message cannot change from one to the other, so a rules message that changes is always sent as a new message."""
    shown = book.embeds(rules_language or language)
    if shown is None:
        return {"view": RulesMessageView(book, language, editable=editable, rules_language=rules_language)}

    reply: dict[str, Any] = {"embeds": shown.embeds}
    if shown.content:
        reply["content"] = shown.content
    if editable:
        reply["view"] = RulesEmbedView(language)
    return reply


class RulesModal(Modal):
    """The window that asks how to change the rules: made with the container builder or the embed builder - or the built-in
    text back - in which language, and whether everybody has to accept them again. It starts with the language of the
    server (and the way the rules were made before)."""

    def __init__(self, language: SupportedLanguage) -> None:
        """`language` is the language of the server: the window speaks it and starts with it."""
        super().__init__(title=text(language, "modal.title"), timeout=RULES_EDITOR_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language

        self.language_input: Select = Select(
            options=[
                SelectOption(
                    label=translate(language, f"common.language.{member.value}"),
                    value=member.value,
                    emoji=LANGUAGE_EMOJIS[member],
                    default=member is language,
                )
                for member in SupportedLanguage
            ]
        )
        current = get_runtime().rules.replaced(language)
        before: RulesKind = current.kind if current is not None else RulesKind.CONTAINER
        self.how_input: RadioGroup = RadioGroup(
            options=[
                *(
                    RadioOption(
                        label=text(language, f"modal.how.{kind.value}"),
                        value=kind.value,
                        description=text(language, f"modal.how.{kind.value}_description"),
                        default=kind is before,
                    )
                    for kind in RulesKind
                ),
                RadioOption(
                    label=text(language, "modal.how.built_in"),
                    value=BUILT_IN,
                    description=text(language, "modal.how.built_in_description"),
                ),
            ]
        )
        self.reaccept_input: RadioGroup = RadioGroup(
            options=[
                RadioOption(label=text(language, "modal.reaccept.no"), value="no", default=True),
                RadioOption(label=text(language, "modal.reaccept.yes"), value="yes"),
            ]
        )

        self.add_item(Label(text=text(language, "modal.language.label"), component=self.language_input))
        self.add_item(Label(text=text(language, "modal.how.label"), component=self.how_input))
        self.add_item(
            Label(
                text=text(language, "modal.reaccept.label"),
                description=text(language, "modal.reaccept.description"),
                component=self.reaccept_input,
            )
        )

    async def interaction_check(self, interaction: Interaction) -> bool:
        """Only the Global-Team may send the window in - checked again when it is sent."""
        return await only_the_team(interaction, self.language)

    async def on_submit(self, interaction: Interaction) -> None:
        """Bring the built-in text back, or open the builder the rules are made in."""
        target = SupportedLanguage(self.language_input.values[0])
        reaccept: bool = self.reaccept_input.value == "yes"
        how: str | None = self.how_input.value
        if how == BUILT_IN:
            await self._reset(interaction, target, reaccept=reaccept)
            return

        await open_builder(interaction, self.language, target, RulesKind(how or RulesKind.CONTAINER), reaccept=reaccept)

    async def _reset(self, interaction: Interaction, target: SupportedLanguage, *, reaccept: bool) -> None:
        """Bring the built-in text of the language back and show the rules - in a message of their own: the message the
        window was opened from may be one of embeds, which cannot become one of Components V2."""
        runtime: GlobalChatRuntime = get_runtime()
        # TODO(global-team-log): write the reset to the Global-Team log once it exists (#40).
        await runtime.rules.reset(target, require_reacceptance=reaccept)

        reply = rules_reply(runtime.rules, self.language, editable=True, rules_language=target)
        await interaction.response.send_message(**reply, ephemeral=True)


#
#                                       THE BUILDERS
#


async def open_builder(
    interaction: Interaction, language: SupportedLanguage, target: SupportedLanguage, kind: RulesKind, *, reaccept: bool
) -> None:
    """Open the container builder or the embed builder in a message of its own - set up to hand the rules over (the button
    that sends a message sets the rules, there is a way back, and no buttons and no dropdowns). It starts with the rules
    the language has now, if they were made with the same builder."""
    channel = interaction.channel
    if not isinstance(interaction.user, Member) or not isinstance(channel, GuildChannel | Thread):
        await interaction.response.send_message(text(language, "no_permission"), ephemeral=True)
        return

    hand_over = HandOver(
        label=text(language, "set"),
        back_label=text(language, "back"),
        on_set=lambda taken, payload: set_rules(taken, language, target, payload, reaccept=reaccept),
        on_back=dismiss,
    )
    current = get_runtime().rules.replaced(target)
    before = current if current is not None and current.kind is kind else None
    common: dict[str, Any] = {
        "guild_id": interaction.user.guild.id,
        "slashcmd_author_id": interaction.user.id,
        "slashcmd_author": interaction.user,
        "slashcmd_channel": channel,
        "language": language,
        "hand_over": hand_over,
    }

    if kind is RulesKind.EMBED:
        embeds: list[Embed] = rebuilt_embeds(before.components) if before is not None else []
        content: str = before.content if before is not None else translate(language, "builder.embed.main.default_content")
        embed_session = BuilderSession(content=content, embeds=embeds, **common)
        embed_view = EmbedBuilderGUI(embed_session)
        track_embed_view(embed_view)
        await interaction.response.send_message(
            content=embed_view.content, embeds=embed_view.embeds, view=embed_view, ephemeral=True
        )
        embed_view.message = await interaction.original_response()
        return

    container_session = ContainerBuilderSession(**common)
    if before is not None:
        nodes, _ = nodes_from_data(container_session, before.components)
        if nodes:
            container_session.components = nodes
    container_view = MainView(container_session)
    track_container_view(container_view)
    await interaction.response.send_message(view=container_view, ephemeral=True)
    container_view.message = await interaction.original_response()
    await send_overflow_notes(interaction, container_view)


async def set_rules(
    interaction: Interaction,
    language: SupportedLanguage,
    target: SupportedLanguage,
    payload: MessagePayload,
    *,
    reaccept: bool,
) -> str | None:
    """Make what the builder handed over the rules of `target`. Returns what is wrong with it (the builder stays open)."""
    if not may_edit(interaction):
        return text(language, "no_permission")

    assert isinstance(interaction.user, Member)
    kind: RulesKind = RulesKind.EMBED if payload.kind is PayloadKind.EMBED else RulesKind.CONTAINER
    problem: RulesProblem | None = check_rules(kind, payload.text, payload.data)
    if problem is not None:
        return text(language, f"problem.{problem.value}", limit=PROBLEM_LIMITS.get(problem, 0))

    runtime: GlobalChatRuntime = get_runtime()
    # TODO(global-team-log): write this change (language, kind, team member, new acceptance?) to the Global-Team log once
    #  it exists (#40).
    await runtime.rules.replace(
        target,
        kind=kind,
        content=payload.text,
        components=payload.data,
        set_by=interaction.user.id,
        require_reacceptance=reaccept,
    )

    # The builder's message goes: it may be a message with embeds, which cannot become one of Components V2. The rules that
    # were set take its place - nothing is said besides them, they are the answer.
    await dismiss(interaction)
    reply = rules_reply(runtime.rules, language, editable=True, rules_language=target)
    await interaction.followup.send(**reply, ephemeral=True)
    return None
