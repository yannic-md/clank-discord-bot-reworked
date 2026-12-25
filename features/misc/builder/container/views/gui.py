from discord import ButtonStyle, Colour, Interaction, SelectOption
from discord.ui import ActionRow, Container, TextDisplay

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS
from features.misc.builder.container.modals.webhook import ChannelModal
from features.misc.builder.container.models import (
    ALLOWED_CHILD_KINDS,
    INTERACTIVE_VALUE,
    KIND_EMOJIS,
    MESSAGE_CONTENT_EMOJI,
    MESSAGE_CONTENT_VALUE,
    ORDER_VALUE,
    ComponentKind,
)
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import kind_label, t, ts
from features.misc.builder.container.util.render import preview_items
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.container.util.tree import content_nodes, count_by_kind, non_empty_nodes
from features.misc.builder.container.views.base import (
    BuilderLayoutView,
    add_button,
    add_select,
    component_count,
    info_container,
    show,
)
from features.misc.builder.interactive.models import INTERACTIVE_EMOJI, MessagePayload, PayloadKind
from features.misc.builder.library.ui.template_screens import reload_catalog
from features.misc.builder.session import Sample

_PLACEHOLDER_CONTROLS: int = 9
"""The components of the controls of a builder with placeholders: a row of three buttons, the row of the two buttons for the
placeholders and the row of the dropdown."""


def _fits_beside_the_controls(components: int) -> bool:
    """Whether a message of `components` components leaves room for the row of the buttons for the placeholders."""
    return components + _PLACEHOLDER_CONTROLS <= MAX_V2_TOTAL_COMPONENTS


class MainView(BuilderLayoutView):
    """Main screen of the container builder: a live preview with the controls to edit and send it."""

    def __init__(
        self,
        session: ContainerBuilderSession,
        *,
        error: str | None = None,
        notice: str | None = None,
        sample: Sample | None = None,
    ) -> None:
        """`error` and `notice` are optional status boxes shown above the controls; `sample` is shown in place of the
        message being built."""
        from features.misc.builder.container.views.component_list import ComponentKindListView
        from features.misc.builder.container.views.interactive import InteractiveHubView
        from features.misc.builder.container.views.order import ComponentOrderView
        from features.misc.builder.container.views.send import SendConfirmView, save_message_changes
        from features.misc.builder.container.views.templates import TemplatesView
        from features.misc.builder.container.views.webhook import WebhookView

        super().__init__()
        self.session = session
        self.sample = sample

        for item in preview_items(session, non_empty_nodes(session.components)) if sample is None else sample.items:
            self.add_preview(item)
        tools = None if session.hand_over is None else session.hand_over.placeholders
        # (a message that fills the builder leaves no room for a row of its own: then only the variables are offered)
        own_row: bool = tools is not None and _fits_beside_the_controls(component_count(self))

        nav_row: ActionRow = ActionRow()

        def built() -> MessagePayload:
            """What was built, as it is handed over."""
            data = [node_to_data(node, session.library) for node in non_empty_nodes(session.components)]
            return MessagePayload("", PayloadKind.CONTAINER, None, data)

        async def on_sample(interaction: Interaction) -> None:
            """Switch between the placeholders and sample data in their place."""
            assert tools is not None
            if sample is not None:
                await show(interaction, MainView(session))
                return

            await interaction.response.defer()
            shown: Sample | str = await tools.sample(interaction, built())
            if isinstance(shown, str):
                await show(interaction, MainView(session, error=shown))
            elif not _fits_beside_the_controls(sum(component_count(part) for part in shown.items)):
                await show(interaction, MainView(session, error=tools.too_large))
            else:
                await show(interaction, MainView(session, sample=shown))

        async def on_variables(interaction: Interaction) -> None:
            """List the placeholders."""
            assert tools is not None
            await tools.variables(interaction, built())

        async def on_send(interaction: Interaction) -> None:
            """Ask for confirmation before sending, unless there is nothing to send."""
            if not non_empty_nodes(session.components):
                empty_error = t(session.language, "errors.nothing_to_send")
                await show(interaction, MainView(session, error=empty_error))
                return
            await show(interaction, SendConfirmView(session))

        async def on_webhook(interaction: Interaction) -> None:
            """Open the webhook screen."""
            await show(interaction, WebhookView(session))

        async def on_channel(interaction: Interaction) -> None:
            """Open the modal to choose the target channel."""
            await interaction.response.send_modal(ChannelModal(session))

        async def on_templates(interaction: Interaction) -> None:
            """Reload the templates the user can use and open the template screen."""
            await reload_catalog(session)
            await show(interaction, TemplatesView(session))

        async def on_save(interaction: Interaction) -> None:
            """Save the changes to the message being edited."""
            await save_message_changes(interaction, session, self)

        async def on_hand_over(interaction: Interaction) -> None:
            """Hand the message over - or show what is wrong with it."""
            assert session.hand_over is not None
            problem: str | None = await session.hand_over.on_set(interaction, built())
            if problem is not None:
                await show(interaction, MainView(session, error=problem))
                return
            self.stop()

        async def on_leave(interaction: Interaction) -> None:
            """Leave the builder without handing anything over."""
            assert session.hand_over is not None
            await session.hand_over.on_back(interaction)
            self.stop()

        if session.hand_over is not None:
            # The message is handed over, not sent: no webhook and no channel to choose.
            add_button(nav_row, on_leave, label=session.hand_over.back_label, style=ButtonStyle.gray, emoji="◀️")
            add_button(nav_row, on_hand_over, label=session.hand_over.label, style=ButtonStyle.green, emoji="✅")
        elif session.edit_mode:
            # Editing one of the bot's own messages in place: nothing to send, so no webhook/channel either.
            add_button(
                nav_row, on_save, label=ts(session.language, "buttons.edit_save"), style=ButtonStyle.green, emoji="💾"
            )
        else:
            add_button(nav_row, on_send, label=ts(session.language, "buttons.send"), style=ButtonStyle.green, emoji="📨")
            can_manage_webhooks = session.target_channel.permissions_for(session.slashcmd_author).manage_webhooks
            add_button(
                nav_row,
                on_webhook,
                label=ts(session.language, "buttons.webhook"),
                style=ButtonStyle.blurple,
                emoji="📢",
                disabled=not can_manage_webhooks,
            )
            if session.channel is not None:
                channel_label = f"#{session.channel.name}"[:80]  # show the chosen channel's name
                add_button(nav_row, on_channel, label=channel_label, style=ButtonStyle.gray)
            else:
                add_button(
                    nav_row,
                    on_channel,
                    label=ts(session.language, "buttons.channel"),
                    style=ButtonStyle.gray,
                    emoji="🔗",
                )
        add_button(nav_row, on_templates, label=ts(session.language, "buttons.templates"), style=ButtonStyle.red, emoji="📂")
        tools_row: ActionRow = ActionRow()
        if tools is not None:
            done: bool = tools.complete(built())
            if own_row:
                add_button(
                    tools_row,
                    on_sample,
                    label=tools.off_label if sample is None else tools.on_label,
                    style=ButtonStyle.gray if sample is None else ButtonStyle.blurple,
                    emoji="👁️",
                )
            add_button(
                tools_row if own_row else nav_row,
                on_variables,
                label=tools.variables_label,
                style=ButtonStyle.blurple if done else ButtonStyle.gray,
                emoji="✅" if done else "🔤",
            )
        self.add_item(nav_row)
        if tools_row.children:
            self.add_item(tools_row)

        select_row: ActionRow = ActionRow()
        container_count = count_by_kind(session.components, ComponentKind.CONTAINER)
        options = [
            SelectOption(
                label=f"{kind_label(session.language, ComponentKind.CONTAINER)} ({container_count})",
                description=t(session.language, "select.container.description"),
                value=ComponentKind.CONTAINER.value,
                emoji=KIND_EMOJIS[ComponentKind.CONTAINER],
            ),
            SelectOption(
                label=f"{t(session.language, 'select.content.label')} ({len(content_nodes(session.components))})",
                description=t(session.language, "select.content.description"),
                value=MESSAGE_CONTENT_VALUE,
                emoji=MESSAGE_CONTENT_EMOJI,
            ),
            SelectOption(
                label=f"{ts(session.language, 'select.interactive.label')} ({len(session.library.items)})",
                description=ts(session.language, "select.interactive.description"),
                value=INTERACTIVE_VALUE,
                emoji=INTERACTIVE_EMOJI,
            ),
            SelectOption(
                label=t(session.language, "select.order.label"),
                description=t(session.language, "select.order.description"),
                value=ORDER_VALUE,
                emoji="🔀",
            ),
        ]

        if session.hand_over is not None:  # what is handed over has no buttons and no dropdowns
            options = [option for option in options if option.value != INTERACTIVE_VALUE]

        async def on_select(interaction: Interaction) -> None:
            """Open the screen for the chosen entry: containers, message content, buttons or order."""
            value = component_select.values[0]
            if value == MESSAGE_CONTENT_VALUE:
                await show(interaction, MessageContentView(session))
                return
            if value == ORDER_VALUE:
                await show(interaction, ComponentOrderView(session, parent_id=None))
                return
            if value == INTERACTIVE_VALUE:
                session.active_item_id = None  # the screen opens on its overview, nothing selected
                await show(interaction, InteractiveHubView(session))
                return
            await show(interaction, ComponentKindListView(session, kind=ComponentKind.CONTAINER, parent_id=None))

        component_select = add_select(
            select_row, on_select, options=options, placeholder=ts(session.language, "select.placeholder")
        )
        self.add_item(select_row)

        if notice:
            self.add_status(Container(TextDisplay(notice), accent_colour=Colour.orange()))
        if error:
            self.add_error(error)


class MessageContentView(BuilderLayoutView):
    """Hub for components that sit directly in the message (outside of any container)."""

    def __init__(self, session: ContainerBuilderSession) -> None:
        """Build the screen for components placed directly in the message."""
        from features.misc.builder.container.views.component_list import ComponentKindListView
        from features.misc.builder.container.views.order import ComponentOrderView

        super().__init__()
        self.session = session

        header = f"### {MESSAGE_CONTENT_EMOJI} ~ {t(session.language, 'select.content.label')}"
        description = t(session.language, "info.content.description")
        self.add_item(info_container(f"{header}\n{description}"))

        nav_row: ActionRow = ActionRow()

        async def on_back(interaction: Interaction) -> None:
            """Go back to the main screen."""
            await show(interaction, MainView(session))

        add_button(nav_row, on_back, label=ts(session.language, "buttons.back"), style=ButtonStyle.gray, emoji="◀️")

        async def on_order(interaction: Interaction) -> None:
            """Open the order screen for the components in the message."""
            await show(interaction, ComponentOrderView(session, parent_id=None, content_only=True))

        content_count = len(content_nodes(session.components))
        add_button(
            nav_row,
            on_order,
            label=t(session.language, "buttons.order"),
            style=ButtonStyle.gray,
            emoji="🔀",
            disabled=content_count < 2,
        )
        self.add_item(nav_row)

        options = [
            SelectOption(
                label=f"{kind_label(session.language, kind)} ({sum(1 for node in session.components if node.kind == kind)})",
                description=t(session.language, f"select.{kind.value}.description"),
                value=kind.value,
                emoji=KIND_EMOJIS[kind],
            )
            for kind in ALLOWED_CHILD_KINDS
        ]

        async def on_select(interaction: Interaction) -> None:
            """Open the list for the chosen component kind."""
            value = content_select.values[0]
            await show(interaction, ComponentKindListView(session, kind=ComponentKind(value), parent_id=None))

        select_row: ActionRow = ActionRow()
        content_select = add_select(
            select_row, on_select, options=options, placeholder=t(session.language, "placeholders.content_select")
        )
        self.add_item(select_row)
