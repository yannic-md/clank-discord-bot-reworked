from collections.abc import Callable, Mapping
from typing import Any, ClassVar

from discord import ButtonStyle, Embed, Interaction, SelectOption
from discord.ui import Button, Item, Modal, Select, button, select

from core.i18n.translator import translate
from features.misc.builder.embed.modals import (
    ChannelModal,
    EmbedAuthorModal,
    EmbedColourModal,
    EmbedFooterModal,
    EmbedImagesModal,
    EmbedTimestampModal,
    EmbedTitleDescModal,
    MessageContentModal,
)
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.embed_ops import move_active_embed, non_empty_embeds
from features.misc.builder.embed.util.placement import placed_item_ids
from features.misc.builder.embed.validation import append_error
from features.misc.builder.embed.views.base import (
    BuilderScreenView,
    create_embed_label,
    show,
)
from features.misc.builder.embed.views.embed_list import EmbedListView
from features.misc.builder.embed.views.fields import EmbedFieldsView
from features.misc.builder.embed.views.interactive import InteractiveHubView
from features.misc.builder.embed.views.send import SendConfirmView, save_message_changes
from features.misc.builder.embed.views.templates import TemplatesView
from features.misc.builder.embed.views.webhook import WebhookView
from features.misc.builder.interactive.editor.overview import owned_counts, owned_text
from features.misc.builder.interactive.models import INTERACTIVE_EMOJI, MessagePayload, PayloadKind
from features.misc.builder.library.ui.template_screens import reload_catalog
from features.misc.builder.session import Sample

_SELECT_OPTION_VALUES: list[tuple[str, str]] = [
    ("embed_list", "🗂️"),
    ("embed_buttons", INTERACTIVE_EMOJI),
    ("embed_content", "💬"),
    ("embed_colors", "🎨"),
    ("embed_title", "✏️"),
    ("embed_images", "🖼️"),
    ("embed_author", "👤"),
    ("embed_fields", "🧩"),
    ("embed_footer", "🦶"),
    ("embed_timestamp", "⏰"),
]


def _select_key(value: str, field: str) -> str:
    """Locale key of the `field` (`label` / `description`) of a main-menu entry. The buttons entry reads the
    text both builders share; every other entry has its own."""
    if value == "embed_buttons":
        return f"builder.select.interactive.{field}"

    return f"builder.embed.select.{value}.{field}"


class EmbedBuilderGUI(BuilderScreenView):
    """Main screen of the embed builder: a live preview with the controls to edit and send it."""

    _MODALS: ClassVar[Mapping[str, Callable[[BuilderSession], Modal]]] = {
        "embed_content": lambda session: MessageContentModal(session),
        "embed_colors": lambda session: EmbedColourModal(session),
        "embed_title": lambda session: EmbedTitleDescModal(session),
        "embed_images": lambda session: EmbedImagesModal(session),
        "embed_author": lambda session: EmbedAuthorModal(session),
        "embed_footer": lambda session: EmbedFooterModal(session),
        "embed_timestamp": lambda session: EmbedTimestampModal(session),
    }

    def __init__(self, session: BuilderSession, *, sample: Sample | None = None) -> None:
        """Build the preview from the non-empty embeds (or show `sample` in their place) and enable the controls that
        apply."""
        super().__init__()
        self.session: BuilderSession = session
        self.sample = sample
        self.content: str | None = session.message_content if sample is None else sample.content or None

        # Discord rejects a completely empty embed outright, so the live preview only ever
        # shows embeds that actually have some content - `session.embeds` itself keeps every
        # embed (including blank ones being edited) for the editing screens to index into.
        self.embeds: list[Embed] = non_empty_embeds(session.embeds) if sample is None else list(sample.embeds)

        if session.hand_over is not None:
            # The message is handed over, not sent: no webhook and no channel to choose, nothing to save.
            self.remove_item(self.save_button)
            self.remove_item(self.webhook_button)
            self.remove_item(self.channel_button)
            self.send_button.label = session.hand_over.label
            self.send_button.emoji = "✅"
            # The way back is not one of the buttons of the class (the row has no room for it next to all the others) and
            # it comes first: the buttons are put in their order anew.
            back_button: Button = Button(label=session.hand_over.back_label, emoji="◀️", style=ButtonStyle.gray, row=0)
            back_button.callback = self._on_back  # type: ignore[method-assign]
            self.remove_item(self.send_button)
            self.remove_item(self.manage_template)
            self.add_item(back_button)
            self.add_item(self.send_button)
            self.add_item(self.manage_template)
            tools = session.hand_over.placeholders
            if tools is not None:
                # (the buttons for the placeholders take the second row: the dropdown and the embed controls move down)
                lower: list[Item[Any]] = [item for item in self.children if item.row]  # (everything below row 0)
                for item in lower:  # (all of them out first: a row takes no more than it has room for)
                    self.remove_item(item)
                for item in lower:
                    item.row = 2 if isinstance(item, Select) else 3
                    self.add_item(item)
                sample_label: str = tools.off_label if sample is None else tools.on_label
                sample_style: ButtonStyle = ButtonStyle.gray if sample is None else ButtonStyle.blurple
                sample_button: Button = Button(label=sample_label, emoji="👁️", style=sample_style, row=1)
                sample_button.callback = self._on_sample  # type: ignore[method-assign]
                done: bool = tools.complete(self._built())
                variables_button: Button = Button(
                    label=tools.variables_label,
                    emoji="✅" if done else "🔤",
                    style=ButtonStyle.blurple if done else ButtonStyle.gray,
                    row=1,
                )
                variables_button.callback = self._on_variables  # type: ignore[method-assign]
                self.add_item(sample_button)
                self.add_item(variables_button)
        elif session.edit_mode:
            self.remove_item(self.send_button)
            self.remove_item(self.webhook_button)
            self.remove_item(self.channel_button)
            self.save_button.label = translate(session.language, "builder.buttons.edit_save")
            self.save_button.emoji = "💾"
        else:
            self.remove_item(self.save_button)
            self.send_button.label = translate(session.language, "builder.buttons.send")
            self.send_button.emoji = "📨"
            self.webhook_button.label = translate(session.language, "builder.buttons.webhook")
            self.webhook_button.emoji = "📢"
            self.webhook_button.disabled = not session.target_channel.permissions_for(
                session.slashcmd_author
            ).manage_webhooks

            if session.channel is not None:
                self.channel_button.label = f"#{session.channel.name}"  # show channel name
            else:
                self.channel_button.label = translate(session.language, "builder.buttons.channel")
                self.channel_button.emoji = "🔗"

        self.manage_template.label = translate(session.language, "builder.buttons.templates")
        self.manage_template.emoji = "📂"

        self.edit_options.placeholder = translate(session.language, "builder.select.placeholder")
        self.edit_options.options = [
            SelectOption(
                emoji=emoji,
                label=translate(session.language, _select_key(value, "label")),
                description=translate(session.language, _select_key(value, "description")),
                value=value,
            )
            for value, emoji in _SELECT_OPTION_VALUES
            if session.hand_over is None or value != "embed_buttons"  # what is handed over has no buttons and no dropdowns
        ]

        # Show which embed is currently active - and let it be reordered right here -
        # only when there's more than one embed to confuse it with.
        if len(session.embeds) > 1:
            self.active_embed_label.label = create_embed_label(session, session.active_embed, session.active_embed_index + 1)
            self.main_up_button.label = translate(session.language, "builder.buttons.up")
            self.main_up_button.emoji = "⬆️"
            self.main_down_button.label = translate(session.language, "builder.buttons.down")
            self.main_down_button.emoji = "⬇️"
            self.main_up_button.disabled = session.active_embed_index <= 0
            self.main_down_button.disabled = session.active_embed_index >= len(session.embeds) - 1
        else:
            self.remove_item(self.active_embed_label)
            self.remove_item(self.main_up_button)
            self.remove_item(self.main_down_button)

        # What the message has in the way of buttons and dropdowns, below the dropdown. Only information: disabled.
        owned: str | None = owned_text(session.language, *owned_counts(session.library, placed_item_ids(session)))
        if owned is not None and session.hand_over is None:
            self.add_item(Button(label=owned, style=ButtonStyle.gray, disabled=True, row=3, custom_id="embed:gui:owned"))

    @select(
        cls=Select,
        placeholder="Was möchtest du bearbeiten?",
        min_values=1,
        max_values=1,
        row=1,
        custom_id="embed:gui:edit_options",
    )
    async def edit_options(self: EmbedBuilderGUI, interaction: Interaction, select_obj: Select) -> None:
        """Open the editor chosen in the dropdown."""
        value: str = select_obj.values[0]
        if value == "embed_list":
            await show(interaction, EmbedListView(self.session))
            return

        if value == "embed_buttons":
            self.session.active_item_id = None  # the screen opens on its overview, nothing selected
            await show(interaction, InteractiveHubView(self.session))
            return

        if value != "embed_content" and not self.session.embeds:
            # Mirrors how e.g. the colour editor already conjures up a placeholder title:
            # picking any per-embed editor with nothing to edit yet creates a blank embed.
            # `embed_content` is excluded since it edits `session.content`, not an embed.
            self.session.embeds.append(Embed())
            self.session.active_embed_index = 0

        if value == "embed_fields":
            await show(interaction, EmbedFieldsView(self.session))
            return

        await interaction.response.send_modal(self._MODALS[value](self.session))

    @button(label="Senden", style=ButtonStyle.green, row=0, custom_id="embed:gui:send")
    async def send_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Ask for confirmation before sending - or, if the builder hands its message over, hand it over."""
        hand_over = self.session.hand_over
        if hand_over is None:
            await show(interaction, SendConfirmView(self.session))
            return

        problem: str | None = await hand_over.on_set(interaction, self._built())
        if problem is not None:
            await append_error(interaction, self.embeds, self, problem)
            return
        self.stop()

    def _built(self) -> MessagePayload:
        """What was built, as it is handed over."""
        embeds: list[dict[str, object]] = [dict(embed.to_dict()) for embed in non_empty_embeds(self.session.embeds)]
        return MessagePayload(self.session.content, PayloadKind.EMBED, None, embeds)

    async def _on_sample(self, interaction: Interaction) -> None:
        """Switch between the placeholders and sample data in their place."""
        assert self.session.hand_over is not None and self.session.hand_over.placeholders is not None
        if self.sample is not None:
            await show(interaction, EmbedBuilderGUI(self.session))
            return

        await interaction.response.defer()
        shown: Sample | str = await self.session.hand_over.placeholders.sample(interaction, self._built())
        if isinstance(shown, str):
            await append_error(interaction, self.embeds, self, shown)
            return
        await show(interaction, EmbedBuilderGUI(self.session, sample=shown))

    async def _on_variables(self, interaction: Interaction) -> None:
        """List the placeholders."""
        assert self.session.hand_over is not None and self.session.hand_over.placeholders is not None
        await self.session.hand_over.placeholders.variables(interaction, self._built())

    async def _on_back(self, interaction: Interaction) -> None:
        """Leave the builder without handing anything over."""
        assert self.session.hand_over is not None
        await self.session.hand_over.on_back(interaction)
        self.stop()

    @button(label="Änderung speichern", style=ButtonStyle.green, row=0, custom_id="embed:gui:save")
    async def save_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Save the changes to the message being edited."""
        await save_message_changes(interaction, self.session, self)

    @button(label="Webhook", style=ButtonStyle.blurple, row=0, custom_id="embed:gui:webhook")
    async def webhook_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Open the webhook screen."""
        await show(interaction, WebhookView(self.session))

    @button(label="Kanal", style=ButtonStyle.gray, row=0, custom_id="embed:gui:channel")
    async def channel_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Open the modal to choose the target channel."""
        await interaction.response.send_modal(ChannelModal(self.session))

    @button(label="Embed-Vorlagen", style=ButtonStyle.red, row=0, custom_id="embed:gui:manage_template")
    async def manage_template(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Reload the templates the user can use and open the template screen."""
        await reload_catalog(self.session)
        await show(interaction, TemplatesView(self.session))

    @button(label="Active embed", style=ButtonStyle.gray, row=2, disabled=True)
    async def active_embed_label(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Disabled button that only labels the position controls."""

    @button(label="Up", style=ButtonStyle.blurple, row=2, custom_id="embed:gui:main_up")
    async def main_up_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Move the active embed one position up."""
        move_active_embed(self.session, -1)
        await show(interaction, EmbedBuilderGUI(self.session))

    @button(label="Down", style=ButtonStyle.blurple, row=2, custom_id="embed:gui:main_down")
    async def main_down_button(self: EmbedBuilderGUI, interaction: Interaction, _button: Button) -> None:
        """Move the active embed one position down."""
        move_active_embed(self.session, 1)
        await show(interaction, EmbedBuilderGUI(self.session))
