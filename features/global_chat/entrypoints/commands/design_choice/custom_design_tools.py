from dataclasses import replace
from typing import Any

from discord import Colour, Interaction, Member, SelectOption, SeparatorSpacing, User
from discord.ui import ActionRow, Container, LayoutView, Select, Separator, TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.registry import GuildConfig
from features.global_chat.designs.custom.check import (
    REFUSALS,
    DesignFinding,
    DesignProblem,
    check_design,
    required_state,
)
from features.global_chat.designs.custom.renderer import DesignEmpty, DesignTooLong, DesignTooMany, compose_custom
from features.global_chat.designs.custom.variables import REQUIRED
from features.global_chat.entrypoints.commands.design_choice.design import sample_message
from features.global_chat.message_flow.model import ChatMessage
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.session import BUILDER_VIEW_TIMEOUT, PlaceholderTools, Sample

SAMPLE_PICTURE: str = "https://cdn.discordapp.com/embed/avatars/4.png"
"""The picture of the sample message, so that the place of the media can be seen."""

VARIABLE_GROUPS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    (
        "user",
        (
            ("user", "user.mention"),
            ("user.name",),
            ("user.username",),
            ("user.id",),
            ("user.rank",),
            ("user.rank_emoji",),
            ("user.level",),
            ("user.profile",),
        ),
    ),
    (
        "server",
        (
            ("server", "server.invite"),
            ("server.join",),
            ("server.name",),
            ("server.members",),
            ("server.online",),
            ("server.bots",),
            ("server.stats",),
            ("server.description",),
        ),
    ),
    (
        "message",
        (("message",), ("sent_by",), ("reply",), ("reply.title",), ("reply.text",), ("links",), ("media",)),
    ),
    ("bot", (("bot", "bot.invite"), ("bot.name",))),
    ("pictures", (("user.avatar",), ("user.avatar_original",), ("server.icon",), ("user.rank_icon",))),
)
"""All placeholders as they are listed: in groups, those that mean the same together."""

OVERVIEW: str = "overview"
"""The category of the variables answer that shows the required ones."""
CATEGORY_EMOJIS: dict[str, str] = {
    OVERVIEW: "✅",
    "user": "👤",
    "server": "🏠",
    "message": "💬",
    "bot": "🤖",
    "pictures": "🖼️",
}
"""The choices of the dropdown of the variables answer, in their order: the overview and the groups."""


def language_name(language: SupportedLanguage, named: SupportedLanguage) -> str:
    """What the language `named` is called in `language`."""
    return translate(language, f"common.language.{named.value}")


def custom_text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    """A text about the custom design."""
    return translate(language, f"global_chat.design.custom.{key}", **variables)


def problem_text(language: SupportedLanguage, finding: DesignFinding) -> str:
    """What to tell about a template that cannot be the design."""
    names: str = ", ".join(f"`{{{name}}}`" for name in finding.names)
    return custom_text(language, f"problem.{finding.problem.value}", names=names)


def template_of(payload: MessagePayload) -> CustomTemplate:
    """The template of what a builder handed over."""
    kind: PayloadKind = PayloadKind.EMBED if payload.kind is PayloadKind.EMBED else PayloadKind.CONTAINER
    return CustomTemplate.of(kind, payload.text, payload.data)


def is_complete(payload: MessagePayload) -> bool:
    """Whether what was built shows every required placeholder where it is seen."""
    missing, hidden = required_state(template_of(payload))
    return not missing and not hidden


def overview_texts(language: SupportedLanguage, target: SupportedLanguage, template: CustomTemplate) -> tuple[str, str]:
    """What the variables are for, and below it which of the required ones `template` shows - and what else keeps it from
    being the design for `target`."""
    head: str = f"{custom_text(language, 'variables.title')}\n{custom_text(language, 'variables.intro')}"
    missing, hidden = required_state(template)
    lines: list[str] = [custom_text(language, "variables.required")]
    for name, options in REQUIRED:
        mark: str = "❌" if name in missing or name in hidden else "✅"
        shown: str = " · ".join(f"`{{{option}}}`" for option in options)
        about: str = custom_text(language, f"variables.required_about.{name.replace('.', '_')}")
        note: str = f" ({custom_text(language, 'variables.hidden')})" if name in hidden else ""
        lines.append(f"> `{mark}` - {shown} — {about}{note}")

    finding: DesignFinding | None = check_design(template, target)
    listed = (DesignProblem.MISSING, DesignProblem.HIDDEN, DesignProblem.EMPTY)  # (the lines above say that)
    if finding is not None and finding.problem not in listed:
        lines.extend(("", problem_text(language, finding)))
    return head, "\n".join(lines)


def category_texts(language: SupportedLanguage, category: str) -> tuple[str, str]:
    """What the variables of a category are about, and below it all of them."""
    title: str = custom_text(language, "variables.title")
    label: str = custom_text(language, f"variables.categories.{category}.label")
    info: str = custom_text(language, f"variables.categories.{category}.info")
    lines: list[str] = []
    for names in dict(VARIABLE_GROUPS)[category]:
        shown: str = " · ".join(f"`{{{name}}}`" for name in names)
        lines.append(f"> {shown} — {custom_text(language, f'variables.about.{names[0].replace(".", "_")}')}")
    return f"{title} · {CATEGORY_EMOJIS[category]} {label}\n{info}", "\n".join(lines)


class VariablesView(LayoutView):
    """The answer of the variables button: the required placeholders first, all of them by category with the dropdown."""

    def __init__(self, language: SupportedLanguage, target: SupportedLanguage, template: CustomTemplate) -> None:
        """It speaks `language` and tells about `template` (as it is now), a design for `target`."""
        super().__init__(timeout=BUILDER_VIEW_TIMEOUT)
        self.language: SupportedLanguage = language
        self.target: SupportedLanguage = target
        self.template: CustomTemplate = template

        self.head: TextDisplay = TextDisplay("")
        self.body: TextDisplay = TextDisplay("")
        self.category: Select = Select(
            options=[
                SelectOption(
                    label=custom_text(language, f"variables.categories.{name}.label"),
                    value=name,
                    description=custom_text(language, f"variables.categories.{name}.description"),
                    emoji=emoji,
                )
                for name, emoji in CATEGORY_EMOJIS.items()
            ]
        )
        self.category.callback = self._on_category  # type: ignore[method-assign]
        line: Separator = Separator(spacing=SeparatorSpacing.large)
        self.add_item(Container(self.head, line, self.body, accent_colour=Colour.blurple()))
        self.add_item(ActionRow(self.category))
        self.show(OVERVIEW)

    def show(self, category: str) -> None:
        """Put the texts of `category` on the answer."""
        if category == OVERVIEW:
            self.head.content, self.body.content = overview_texts(self.language, self.target, self.template)
        else:
            self.head.content, self.body.content = category_texts(self.language, category)
        for option in self.category.options:
            option.default = option.value == category

    async def _on_category(self, interaction: Interaction) -> None:
        """Show the chosen category."""
        self.show(self.category.values[0])
        await interaction.response.edit_message(view=self)


async def show_variables(
    interaction: Interaction, language: SupportedLanguage, target: SupportedLanguage, payload: MessagePayload
) -> None:
    """Answer with the placeholders, only the admin sees it."""
    view: VariablesView = VariablesView(language, target, template_of(payload))
    await interaction.response.send_message(view=view, ephemeral=True)


async def sample_of(
    interaction: Interaction, language: SupportedLanguage, target: SupportedLanguage, payload: MessagePayload
) -> Sample | str:
    """What was built as a message of the admin would arrive in it - or why it cannot be shown."""
    guild_id = interaction.guild_id
    assert guild_id is not None
    runtime: GlobalChatRuntime = get_runtime()
    config: GuildConfig | None = runtime.registry.get(guild_id)
    if config is None:
        return translate(language, "global_chat.design.not_connected")

    guild = interaction.guild
    user: Member | User = (guild.get_member(interaction.user.id) if guild is not None else None) or interaction.user
    chat: ChatMessage = await sample_message(runtime, replace(config, language=target), user)
    try:
        shown = compose_custom(replace(chat, media_urls=(SAMPLE_PICTURE,)), target, template_of(payload))
    except (DesignTooLong, DesignTooMany, DesignEmpty) as error:
        return problem_text(language, DesignFinding(REFUSALS[type(error)]))

    items = () if shown.view is None else tuple(shown.view.children)
    files = tuple(file.to_discord() for file in shown.files)
    return Sample(shown.content or "", tuple(shown.embeds), items, files)


def placeholder_tools(language: SupportedLanguage, target: SupportedLanguage) -> PlaceholderTools:
    """The buttons of the builder of a design for `target`; they speak `language`."""
    return PlaceholderTools(
        off_label=custom_text(language, "tools.sample_off"),
        on_label=custom_text(language, "tools.sample_on"),
        sample=lambda taken, payload: sample_of(taken, language, target, payload),
        too_large=custom_text(language, "tools.too_large"),
        variables_label=custom_text(language, "tools.variables"),
        variables=lambda taken, payload: show_variables(taken, language, target, payload),
        complete=is_complete,
    )
