from typing import Any

from discord import ButtonStyle, Colour, Interaction, SelectOption, SeparatorSpacing, TextStyle
from discord.ui import (
    ActionRow,
    Button,
    Container,
    Label,
    LayoutView,
    Modal,
    Select,
    Separator,
    TextDisplay,
    TextInput,
)

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import code_span
from features.global_chat.common.ids import utc_now
from features.global_chat.common.sanitize import shorten
from features.global_chat.config import EDIT_WINDOW_SECONDS, MENU_ACCENT_COLOUR, MENU_TIMEOUT_SECONDS
from features.global_chat.entrypoints.commands.navigation import back_button, screen_button
from features.global_chat.entrypoints.commands.sent_messages.message_finder import find_message, own_options
from features.global_chat.entrypoints.commands.sent_messages.own_messages import (
    action_text,
    delete_own_message,
    edit_message,
)
from features.global_chat.message_flow.message_actions import ActionResult, ActionStatus
from features.global_chat.runtime import get_runtime
from features.misc.builder.interactive.editor.screens.controls import Callback

PREVIEW_LENGTH: int = 300  # characters of the chosen message that are shown


def _text(language: SupportedLanguage, key: str, /, **variables: Any) -> str:
    return translate(language, f"global_chat.menu.messages.{key}", **variables)


def _editable(record: MessageRecord) -> bool:
    """Whether the text of a message can still be changed: it is on all servers and young enough."""
    age: float = (utc_now() - record.created_at).total_seconds()
    return record.status is not MessageStatus.PENDING and age <= EDIT_WINDOW_SECONDS


class MessagesView(LayoutView):
    """The recent messages of a user: a list to choose one from, and the buttons to edit or delete it."""

    def __init__(
        self,
        language: SupportedLanguage,
        options: list[SelectOption],
        on_back: Callback | None,
        *,
        selected: MessageRecord | None = None,
        notice: str | None = None,
        done: bool = False,
    ) -> None:
        """Offer `options` and show `selected` with its buttons; `on_back` adds the button that leads back to where the
        list was opened. `notice` says what just happened and `done` whether it was carried out (its box is green then,
        else orange)."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.on_back: Callback | None = on_back
        self.selected: MessageRecord | None = selected
        self.picker: Select[Any] | None = None

        container: Container = Container(accent_colour=Colour(MENU_ACCENT_COLOUR))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(TextDisplay(_text(language, "intro")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        if options:
            for option in options:
                option.default = selected is not None and option.value == str(selected.id)
            picker: Select[Any] = Select(placeholder=_text(language, "placeholder"), options=options)
            picker.callback = self._pick  # type: ignore[method-assign]
            container.add_item(ActionRow(picker))
            self.picker = picker
        else:
            container.add_item(TextDisplay(_text(language, "none")))
        if selected is not None:
            self._add_selected(container, selected)

        container.add_item(Separator(spacing=SeparatorSpacing.large))
        container.add_item(TextDisplay(_text(language, "hint")))
        buttons: list[Button[Any]] = [screen_button(_text(language, "find"), self._ask_message, emoji="🔗")]
        if on_back is not None:
            buttons.insert(0, back_button(language, on_back))  # the way back is first
        container.add_item(ActionRow(*buttons))
        self.add_item(container)
        if notice:
            self.add_item(Container(TextDisplay(notice), accent_colour=Colour.green() if done else Colour.orange()))

    def _add_selected(self, container: Container, record: MessageRecord) -> None:
        """The chosen message and what can be done with it."""
        content: str = shorten(" ".join(record.content.split()), PREVIEW_LENGTH)
        shown: str = code_span(content or translate(self.language, "global_chat.actions.no_text"))
        lines: list[str] = [_text(self.language, "selected", text=shown)]
        editable: bool = _editable(record)
        if not editable:
            lines.append(_text(self.language, "no_edit", minutes=EDIT_WINDOW_SECONDS // 60))
        container.add_item(TextDisplay("\n".join(lines)))

        edit = screen_button(
            _text(self.language, "edit"), self._edit, emoji="✏️", style=ButtonStyle.blurple, disabled=not editable
        )
        delete = screen_button(_text(self.language, "delete"), self._delete, emoji="🗑️", style=ButtonStyle.danger)
        container.add_item(ActionRow(edit, delete))

    async def show(
        self, interaction: Interaction, selected: MessageRecord | None, *, notice: str | None = None, done: bool = False
    ) -> None:
        """Replace the screen by one with `selected` chosen."""
        view = MessagesView(
            self.language, await own_options(interaction), self.on_back, selected=selected, notice=notice, done=done
        )
        await interaction.response.edit_message(view=view)

    async def _pick(self, interaction: Interaction) -> None:
        """Show the message that was chosen from the list."""
        assert self.picker is not None
        record: MessageRecord | None = await get_runtime().store.message(int(self.picker.values[0]))
        if record is None or record.status is MessageStatus.DELETED:
            await self.show(interaction, None, notice=action_text(self.language, ActionResult(ActionStatus.NOT_FOUND)))
            return
        await self.show(interaction, record)

    async def _edit(self, interaction: Interaction) -> None:
        """Open the form with the text of the chosen message."""
        assert self.selected is not None
        await edit_message(interaction, str(self.selected.id))

    async def _delete(self, interaction: Interaction) -> None:
        """Delete the chosen message on all servers and show what is left."""
        assert self.selected is not None
        await interaction.response.defer()
        result: ActionResult = await delete_own_message(interaction, str(self.selected.id))
        done: bool = result.status is ActionStatus.DONE
        gone: str | None = str(self.selected.id) if done else None
        options: list[SelectOption] = [option for option in await own_options(interaction) if option.value != gone]
        notice: str = action_text(self.language, result, "delete")
        await interaction.edit_original_response(
            view=MessagesView(self.language, options, self.on_back, notice=notice, done=done)
        )

    async def _ask_message(self, interaction: Interaction) -> None:
        """Open the window that takes a link or ID of a message that is not in the list."""
        await interaction.response.send_modal(MessageIdModal(self))


class MessageIdModal(Modal):
    """The window a link to a message (or its ID) is pasted into."""

    def __init__(self, screen: MessagesView) -> None:
        """`screen` is shown again, with the message chosen."""
        super().__init__(title=_text(screen.language, "modal.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.screen: MessagesView = screen
        self.link_input: TextInput = TextInput(style=TextStyle.short, max_length=200)
        self.add_item(
            Label(
                text=_text(screen.language, "modal.label"),
                description=_text(screen.language, "modal.description"),
                component=self.link_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Show the message, or say why it cannot be chosen."""
        record: MessageRecord | None = await find_message(interaction.guild_id, self.link_input.value)
        problem: ActionStatus | None = None
        if record is None or record.status is MessageStatus.DELETED:
            problem = ActionStatus.NOT_FOUND
        elif record.author_id != interaction.user.id:
            problem = ActionStatus.NOT_YOURS

        if problem is not None:
            await self.screen.show(interaction, None, notice=action_text(self.screen.language, ActionResult(problem)))
            return
        await self.screen.show(interaction, record)
